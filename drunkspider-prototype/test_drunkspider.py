import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drunkspider import (
    BIDI_CONTROL_CODEPOINTS, CompileError, Diagnostic, _format_codepoints, bounded_marked_line,
    bounded_safe_marked_line, ExecutionInterrupted, RuntimeError_, compile_source, execute, main,
    report_diagnostics, report_error, report_warnings, safe_display, convert_integer,
    TRIM_WHITE_SPACE,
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

_subprocess_run = subprocess.run


def _legacy_view(text):
    output = []
    index = 0
    while index < len(text):
        prefix = next(
            (candidate for candidate in ('[raw] "', '[escaped] "') if text.startswith(candidate, index)),
            None,
        )
        if prefix is None:
            output.append(text[index])
            index += 1
            continue
        index += len(prefix)
        decoded = []
        while index < len(text):
            char = text[index]
            index += 1
            if char == '"':
                break
            if char != "\\" or index >= len(text):
                decoded.append(char)
                continue
            if text[index] in ('\\', '"'):
                decoded.append(text[index])
                index += 1
            elif text.startswith("u{", index):
                end = text.find("}", index + 2)
                if end >= 0:
                    decoded.append(chr(int(text[index + 2:end], 16)))
                    index = end + 1
                else:
                    decoded.append("\\")
            else:
                decoded.append("\\")
        output.extend(decoded)
    return "".join(output)


def _legacy_subprocess_run(*args, **kwargs):
    result = _subprocess_run(*args, **kwargs)
    if isinstance(result.stdout, str):
        result.stdout = _legacy_view(result.stdout)
    if isinstance(result.stderr, str):
        result.stderr = _legacy_view(result.stderr)
    return result


subprocess.run = _legacy_subprocess_run


def _eat_map(destination, received, done, *, function=False, before=""):
    left = "←".join(reversed(received.split("→"))) + "←[input]─"
    padding = " " * len(left)
    entries = ["[function start]" if function else "[start]"]
    if before:
        entries.extend(before.removesuffix("→").split("→"))
    return (
        "".join(padding + entry + "\n" + padding + "↓\n" for entry in entries)
        + left + f"[eat 🪰 as {destination}]\n"
        + padding + "│\n" + padding + "[done]\n"
        + padding + "↓\n" + padding + done + "\n"
    )


class PrototypeTests(unittest.TestCase):
    def test_else_if_continues_from_false_exit(self):
        source = (
            "[☕ = 0]\n"
            "[start]→[if (false)]─[true]→[chirp(\"first\")]→[end]\n"
            "        │\n"
            "        [false]\n"
            "        ↓\n"
            "[else if (true)]─[true]→[chirp(\"second\")]→[end]\n"
            "│\n"
            "[false]\n"
            "↓\n"
            "[else]→[chirp(\"fallback\")]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "second\n")

        fallback = source.replace("[else if (true)]", "[else if (false)]")
        output = io.StringIO()
        execute(compile_source(fallback, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "fallback\n")

    def test_experimental_logical_predicates_in_operands(self):
        for expression, expected in (
            ('(containsText("iced fly", "fly")) && (startsWith("iced fly", "iced "))', True),
            ('(canConvertToNumber("42")) && (endsWith("iced fly", "fly"))', True),
            ('((containsText("coffee", "fly")) || (containsText("coffee", "coffee"))) && (!false)', True),
            ('(containsText("coffee, fly", ",")) && (true)', True),
            ('(containsText(food, "fly")) && (startsWith(food, "iced "))', True),
            ('(false) && (containsText(missing, "x"))', False),
            ('(true) || (containsText(42, "x"))', True),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                setup = '[food = "iced fly"]→' if "food" in expression else ""
                source = f"[☕ = 0]\n[start]→{setup}[ok = {expression}]→[chirp(ok)]→[end]"
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), str(expected).lower() + "\n")
        diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
        diagram = diagram.replace("[eat 🪰 as unused]", '[if((containsText("iced fly", "fly")) && (startsWith("iced fly", "iced ")))]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

    def test_experimental_logical_negated_predicates(self):
        for expression, expected in (
            ('!containsText("coffee", "fly")', True),
            ('!containsText("iced fly", "fly")', False),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                source = f"[☕ = 0]\n[start]→[ok = {expression}]→[chirp(ok)]→[end]"
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), str(expected).lower() + "\n")
        for expression, expected in (
            ('(!containsText("coffee", "fly")) && (true)', True),
            ('(true) || (!containsText(missing, "fly"))', True),
            ('(false) && (!containsText(missing, "fly"))', False),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                source = f"[☕ = 0]\n[start]→[ok = {expression}]→[chirp(ok)]→[end]"
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), str(expected).lower() + "\n")
        diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
        diagram = diagram.replace("[eat 🪰 as unused]", '[if(!containsText("coffee", "fly"))]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

    def test_experimental_logical_negated_predicates_validate_and_type_check(self):
        invalid = '[☕ = 0]\n[start]→[ok = (false) && (!containsText("x"))]→[end]'
        with self.assertRaisesRegex(CompileError, "containsText expects exactly 2 supported arguments"):
            compile_source(invalid, experimental_functions=True)
        invalid_type = (
            '[☕ = 0]\n[start]→[ok = !containsText(42, "x")]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "containsText requires two strings"):
            execute(compile_source(invalid_type, experimental_functions=True), io.StringIO())
        invalid_non_predicate = '[☕ = 0]\n[start]→[ok = !toString("x")]→[end]'
        with self.assertRaises(CompileError):
            compile_source(invalid_non_predicate, experimental_functions=True)

    def test_experimental_logical_chirp_outputs_expression(self):
        for expression, expected in (
            ("(true) && (false)", "false\n"),
            ("(true) && (false) ", "false\n"),
            ("((true) || (false)) && (!true)", "false\n"),
            ('(true) || (containsText(missing, "x"))', "true\n"),
            ('(!containsText("coffee", "x")) && (true)', "true\n"),
            ("((false) && (missing)) || (true)", "true\n"),
        ):
            with self.subTest(expression=expression):
                source = f"[☕ = 0]\n[start]→[chirp({expression})]→[end]"
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[chirp((true))]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[chirp((true) && (false))]→[end]")
        path = ROOT / "examples" / "input_logic_chirp.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\n")

    def test_experimental_logical_predicates_validate_and_report_errors(self):
        invalid = '[☕ = 0]\n[start]→[ok = (false) && (containsText("x"))]→[end]'
        with self.assertRaisesRegex(CompileError, "containsText expects exactly 2 supported arguments"):
            compile_source(invalid, experimental_functions=True)
        invalid_type = (
            '[☕ = 0]\n[start]→[ok = (containsText(42, "x")) && (true)]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "containsText requires two strings"):
            execute(compile_source(invalid_type, experimental_functions=True), io.StringIO())

    def test_experimental_logical_predicates_example(self):
        path = ROOT / "examples" / "input_logic_predicate.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            input="iced fly\n", text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\nfalse\nno meal\n")

    def test_experimental_logical_nested_example_compares_grouping(self):
        for variant, expected in (("chain", "true\ntrue\nmeal ready\n"), ("nested", "true\nfalse\nno meal\n")):
            path = ROOT / "examples" / f"input_logic_{variant}.dso"
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
                input="iced fly\n", text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)
        path = ROOT / "examples" / "input_logic_nested.dso"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (("coffee", "false\ntrue\nmeal ready\n"), ("\n", "false\nfalse\nno meal\n"), ("", "done\n")):
            output = io.StringIO()
            execute(program, output, input_stream=io.StringIO(text))
            self.assertEqual(output.getvalue(), expected)
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(ROOT / "examples" / "input_food.txt"), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "false\ntrue\nmeal ready\n")
        self.assertIn("accepted=true", result.stderr)
        self.assertIn("finished", result.stderr)

    def test_experimental_logical_nested_loop_rechecks_guard(self):
        body = '[start]→[n = 0]→[while(((!containsText("coffee", "tea")) || (false)) && (n < 1))]─[true]→[n = n + 1]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[chirp(n)]→[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_logical_nested_precedence_and_short_circuit(self):
        for expression, expected in (
            ("((true) || (false)) && (false)", False),
            ("(true) || ((false) && (missing))", True),
            ("((false) && (missing)) || ((true) && (!false))", True),
            ("(false) && ((missing) || (42)) || (true)", True),
            ("((true) || (missing)) && ((false) || (false))", False),
            ('( (false) || ("a) || (b" == "a) || (b") ) && (true)', True),
            ("(true) && ((false) || ((true) && (false))) || (false)", False),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                source = f"[☕ = 0]\n[start]→[ok = {expression}]→[chirp(ok)]→[end]"
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), str(expected).lower() + "\n")
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({expression})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                output = io.StringIO()
                execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "yes\n" if expected else "no\n")

    def test_experimental_logical_nested_diagnostics_and_gate(self):
        for expression, error in (
            ("((true) || (skipped)) && (needed)", "undefined variable: needed"),
            ("(false) || ((true) && (42) || (true))", "logical && requires a boolean"),
        ):
            source = f"[☕ = 0]\n[start]→[ok = {expression}]→[end]"
            with self.assertRaisesRegex(RuntimeError_, error) as caught:
                execute(compile_source(source, experimental_functions=True), io.StringIO())
            self.assertEqual(caught.exception.diagnostic.offset, 9)
        for bad in ('(true) || ((true) && (false)', '(true) || ((false) && true)',
                    r'(true) || ((false) && ("bad\q"))', '(false) && ((true) || ())'):
            with self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[ok = {bad}]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[ok = ((true) || (false)) && (true)]→[end]")

    def test_experimental_logical_nested_deep_groups(self):
        expression = "(true) && (" * 1100 + "(false) || (true)" + ")" * 1100
        output = io.StringIO()
        execute(compile_source(
            f"[☕ = 0]\n[start]→[ok = {expression}]→[chirp(ok)]→[end]", experimental_functions=True,
        ), output)
        self.assertEqual(output.getvalue(), "true\n")

    def test_experimental_logical_chain_truth_tables_use_and_before_or(self):
        for first, second in (("&&", "&&"), ("&&", "||"), ("||", "&&"), ("||", "||")):
            for a, b, c in (
                (False, False, False), (False, False, True), (False, True, False), (False, True, True),
                (True, False, False), (True, False, True), (True, True, False), (True, True, True),
            ):
                expression = f"({str(a).lower()}) {first} ({str(b).lower()}) {second} ({str(c).lower()})"
                if first == second == "&&":
                    expected = a and b and c
                elif first == "&&":
                    expected = (a and b) or c
                elif second == "&&":
                    expected = a or (b and c)
                else:
                    expected = a or b or c
                with self.subTest(expression=expression):
                    output = io.StringIO()
                    execute(compile_source(
                        f"[☕ = 0]\n[start]→[matched = {expression}]→[chirp(matched)]→[end]",
                        experimental_functions=True,
                    ), output)
                    self.assertEqual(output.getvalue(), str(expected).lower() + "\n")
                    diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                    diagram = diagram.replace("[eat 🪰 as unused]", f"[if({expression})]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    output = io.StringIO()
                    execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), "yes\n" if expected else "no\n")

    def test_experimental_logical_chain_short_circuits_groups_but_evaluates_needed_alternatives(self):
        for expression, expected in (
            ("(true) || (missing) && (42)", "true"),
            ("(false) && (missing) || (true)", "true"),
            ("(false) && (missing) || (false) && (other)", "false"),
            ("(false) || (true) || (missing)", "true"),
            ("(true) && (false) && (!42) || (true)", "true"),
            ('(false) && ("a" < 1) || (!false)', "true"),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[matched = {expression}]→[chirp(matched)]→[end]",
                    experimental_functions=True,
                ), output)
                self.assertEqual(output.getvalue(), expected + "\n")
        for expression, message in (
            ("(false) && (missing) || (needed)", "undefined variable: needed"),
            ("(false) || (42) && (true)", "logical && requires a boolean value"),
            ("(true) && (false) || (0)", "logical \\|\\| requires a boolean value"),
            ("(false) || (true) && (missing)", "undefined variable: missing"),
        ):
            with self.subTest(expression=expression):
                source = f"[☕ = 0]\n[start]→[local matched = false]→[matched = {expression}]→[chirp(matched)]→[end]"
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[matched = {expression}]") + 1)
                self.assertEqual(output.getvalue(), "")
                self.assertIn('[raw] "matched"=[raw] "false"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())
        source = '[☕ = 0]\n[start]→[chirp(toString(42) + 1)]→[end]'
        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_logical_chain_preserves_quotes_syntax_checks_and_normal_gate(self):
        output = io.StringIO()
        execute(compile_source(
            r'[☕ = 0]' + "\n" +
            r'[start]→[matched = ("a) && (b" == "a) && (b") || (!true) && ("a\"b" == "a\"b")]→[chirp(matched)]→[end]',
            experimental_functions=True,
        ), output)
        self.assertEqual(output.getvalue(), "true\n")
        for expression in (
            r'(true) || (false) && ("bad\q")',
            "(true) || (false) && (missing())",
            "((true) || (false)) && true",
            "(true) && (false) ||", "(true) || false && (true)",
        ):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[matched = {expression}]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[matched = (true) && (false) || (true)]→[end]")

    def test_experimental_logical_chain_preserves_scopes_self_reference_and_all_shared_references(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            "[function start]→[n = n == 42]→[temp = (n) && (true) || (false)]→[chirp(temp)]→"
            "[local flag = false]→[web flag = (flag) && (true) || (false)]→[chirp(flag)]→[chirp(web flag)]→"
            "[local seed = (seed) || (false) && (missing)]→[chirp(seed)]→[ghost = true]→"
            "[sharedSwitch = (n) && (true) || (false)]→[return]\n"
            'function unused()\n[function start]→[ignored = (true) || ("web ghost" == "no") && (web sharedSwitch)]→[return]\n'
            '[start]→[flag = true]→[seed = true]→[local temp = "main"]→[f(42)]→'
            "[chirp(flag)]→[chirp(sharedSwitch)]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.automatic_local_names, {"temp", "ghost"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\ntrue\ntrue\ntrue\nmain\n")

    def test_experimental_logical_chain_rechecks_loop_conditions_and_caffeine(self):
        body = '[start]→[count = 0]→[while((false) || (count < 1) && (!false))]─[true]→[chirp("tick")]→[count = count + 1]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "tick\n")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before while body"):
            execute(compile_source(source.replace("[☕ = 1]", "[☕ = 0]"), experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_logical_chain_evaluates_long_flat_chains_without_recursive_depth(self):
        for operator, operand, expected in (("&&", "true", "true"), ("||", "false", "false")):
            expression = f" {operator} ".join([f"({operand})"] * 1001)
            output = io.StringIO()
            execute(compile_source(
                f"[☕ = 0]\n[start]→[matched = {expression}]→[chirp(matched)]→[end]",
                experimental_functions=True,
            ), output)
            self.assertEqual(output.getvalue(), expected + "\n")

    def test_experimental_logical_chain_example_runs_and_steps_with_input(self):
        path = ROOT / "examples" / "input_logic_chain.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "false\ntrue\nmeal ready\n"),
            ("iced fly\n", "true\ntrue\nmeal ready\n"),
            ("coffee\n", "false\ntrue\nmeal ready\n"), ("fly", "false\ntrue\nmeal ready\n"),
            ("iced coffee\n", "true\nfalse\nno meal\n"), ("tea\n", "false\nfalse\nno meal\n"),
            ("\n", "false\nfalse\nno meal\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('accepted = (found) || (food == "coffee") && (!blocked)', result.stdout)
                else:
                    self.assertEqual(result.stdout, "false\ntrue\nmeal ready\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "false\ntrue\nmeal ready\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("blocked=false", result.stderr)
        self.assertIn("accepted=true", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_logical_binary_truth_tables_and_comparison_not_operands(self):
        for expression, expected in (
            ("(true) && (true)", "true"), ("(true) && (false)", "false"),
            ("(false) && (true)", "false"), ("(false) && (false)", "false"),
            ("(true) || (true)", "true"), ("(true) || (false)", "true"),
            ("(false) || (true)", "true"), ("(false) || (false)", "false"),
            ('(!false) && ("10" < "2")', "true"),
            ('(42 == "42") || (true != 1)', "true"),
            ('("a) && (b" == "a) && (b") && (!false)', "true"),
            (r'("a\"b" == "a\"b") || (!true)', "true"),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[matched = {expression}]→[copy = matched]→[chirp(copy)]→"
                    "[text = toString(matched)]→[chirp(text)]→[end]",
                    experimental_functions=True,
                ), output)
                self.assertEqual(output.getvalue(), f"{expected}\n{expected}\n")
                for kind in ("if", "while"):
                    diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                    diagram = diagram.replace("[eat 🪰 as unused]", f"[{kind}({expression})]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    output = io.StringIO()
                    remaining = execute(compile_source("[☕ = 1]\n" + diagram, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), "yes\n" if expected == "true" else "no\n")
                    self.assertEqual(remaining, 0 if kind == "while" and expected == "true" else 1)

    def test_experimental_logical_binary_short_circuits_undefined_and_invalid_right_values(self):
        for expression, expected in (
            ("(false) && (missing)", "false"), ("(true) || (missing)", "true"),
            ("(false) && (web missing)", "false"), ("(true) || (web missing)", "true"),
            ("(false) && (42)", "false"), ('(true) || ("false")', "true"),
            ("(false) && (!42)", "false"), ("(true) || (!42)", "true"),
            ('(false) && ("a" < 1)', "false"), ('(true) || ("a" < 1)', "true"),
        ):
            with self.subTest(expression=expression):
                output = io.StringIO()
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[matched = {expression}]→[chirp(matched)]→[end]",
                    experimental_functions=True,
                ), output)
                self.assertEqual(output.getvalue(), expected + "\n")
                for kind in ("if", "while"):
                    diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                    diagram = diagram.replace("[eat 🪰 as unused]", f"[{kind}({expression})]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    output = io.StringIO()
                    remaining = execute(compile_source("[☕ = 1]\n" + diagram, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), "yes\n" if expected == "true" else "no\n")
                    self.assertEqual(remaining, 0 if kind == "while" and expected == "true" else 1)

    def test_experimental_logical_binary_evaluated_operands_fail_before_assignment(self):
        for expression, message in (
            ("(42) && (false)", "logical && requires a boolean value"),
            ('("true") || (true)', "logical \\|\\| requires a boolean value"),
            ("(true) && (42)", "logical && requires a boolean value"),
            ("(false) || (0)", "logical \\|\\| requires a boolean value"),
            ("(missing) && (other)", "undefined variable: missing"),
            ("(true) && (missing)", "undefined variable: missing"),
            ("(false) || (web missing)", "undefined variable: missing"),
        ):
            with self.subTest(expression=expression):
                source = f"[☕ = 0]\n[start]→[local matched = false]→[matched = {expression}]→[chirp(matched)]→[end]"
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[matched = {expression}]") + 1)
                self.assertEqual(output.getvalue(), "")
                self.assertIn('[raw] "matched"=[raw] "false"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({expression})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                source = "[☕ = 0]\n" + diagram
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output)
                row = next(index for index, line in enumerate(source.splitlines(), 1) if "[if(" in line)
                self.assertEqual(caught.exception.diagnostic.row, row)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[row - 1].index("[if(") + 1)
                self.assertEqual(output.getvalue(), "")

    def test_experimental_logical_binary_preserves_scopes_self_reference_and_skipped_name_collection(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            "[function start]→[n = n == 42]→[n = (n) && (!false)]→[chirp(n)]→"
            "[temp = (n) && (true)]→[chirp(temp)]→[local flag = false]→"
            "[web flag = (flag) && (true)]→[chirp(flag)]→[chirp(web flag)]→"
            "[local seed = (seed) || (false)]→[chirp(seed)]→[ghost = true]→[sharedSwitch = (n) && (true)]→[return]\n"
            'function unused()\n[function start]→[ignored = (false) && ("web ghost" == "no")]→'
            "[seen = (false) && (web sharedSwitch)]→[return]\n"
            '[start]→[flag = true]→[seed = true]→[local temp = "main"]→[f(42)]→'
            "[chirp(flag)]→[chirp(sharedSwitch)]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.automatic_local_names, {"temp", "ghost"})
        for text in (source, source.replace("web flag =", "🕸 flag =")):
            output = io.StringIO()
            execute(compile_source(text, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), "true\ntrue\nfalse\ntrue\ntrue\ntrue\ntrue\nmain\n")

    def test_experimental_logical_binary_rechecks_both_loop_operators_and_caffeine(self):
        for flag, condition in (("true", "(flag) && (count < 1)"), ("false", "(flag) || (count < 1)")):
            body = f'[start]→[flag = {flag}]→[count = 0]→[while({condition})]─[true]→[chirp("tick")]→[count = count + 1]┘'
            left, right = body.index("[while"), len(body) - 1
            source = (
                "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
                + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
                + " " * left + "│\n" + " " * left + "[false]\n"
                + " " * left + "↓\n" + " " * left + "[end]"
            )
            output = io.StringIO()
            self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
            self.assertEqual(output.getvalue(), "tick\n")
            output = io.StringIO()
            with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before while body"):
                execute(compile_source(source.replace("[☕ = 1]", "[☕ = 0]"), experimental_functions=True), output)
            self.assertEqual(output.getvalue(), "")

    def test_experimental_logical_binary_validates_even_skipped_syntax_and_keeps_gate(self):
        for expression in (
            "true && false", "(true) && false", "true || (false)", "(true) & (false)",
            "((true) && (false)) || (true))",
            "(false) && (missing())", '(false) && (toString("a"))',
            r'(false) && ("bad\q")', r'("bad\q") || (true)',
            "(false) && (1 + +1 == 2)", "!(true) && (false)",
        ):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[matched = {expression}]→[end]", experimental_functions=True)
                diagram = _eat_map("unused", "[end]", "[end]")
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({expression})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                with self.assertRaises(CompileError):
                    compile_source("[☕ = 0]\n" + diagram, experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[matched = (true) && (false)]→[end]")
        output = io.StringIO()
        execute(compile_source(
            '[☕ = 0]\n[start]→[text = "(true) && (false)"]→[chirp(text)]→[end]',
            experimental_functions=True,
        ), output)
        self.assertEqual(output.getvalue(), "(true) && (false)\n")

    def test_experimental_logical_binary_results_remain_boolean_not_numeric(self):
        for following, message in (
            ("[number = matched + 1]", "addition requires numeric values"),
            ("[number = toNumber(matched)]", "toNumber requires"),
        ):
            source = (
                "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                f"[start]→[matched = (true) && (true)]→{following}→[end]"
            )
            with self.assertRaisesRegex(RuntimeError_, message):
                execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_logical_binary_example_runs_and_steps_with_input(self):
        path = ROOT / "examples" / "input_logic.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "true\nmeal ready\n"),
            ("coffee\n", "true\nmeal ready\n"), ("fly", "true\nmeal ready\n"),
            ("🕷️ fly\n", "true\nmeal ready\n"), ("Coffee\n", "false\nno meal\n"),
            ("tea\n", "false\nno meal\n"), ("\n", "false\nno meal\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('accepted = (found) || (food == "coffee")', result.stdout)
                    self.assertIn('if((accepted) && (food != ""))', result.stdout)
                else:
                    self.assertEqual(result.stdout, "true\nmeal ready\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\nmeal ready\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("found=true", result.stderr)
        self.assertIn("accepted=true", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_logical_not_returns_boolean_without_changing_operand(self):
        for operand, expected in (("true", "false"), ("false", "true")):
            with self.subTest(operand=operand):
                source = (
                    f"[☕ = 0]\n[start]→[flag = {operand}]→[opposite = !flag]→[chirp(opposite)]→"
                    "[chirp(flag)]→[copy = opposite]→[text = toString(copy)]→[chirp(text)]→"
                    f"[literal = ! {operand}]→[chirp(literal)]→[end]"
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), f"{expected}\n{operand}\n{expected}\n{expected}\n")

    def test_experimental_logical_not_direct_conditions_preserve_caffeine(self):
        for kind in ("if", "while"):
            for operand, matched in (("true", False), ("false", True)):
                with self.subTest(kind=kind, operand=operand):
                    diagram = _eat_map(
                        "unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]',
                        before=f"[flag = {operand}]→",
                    )
                    diagram = diagram.replace("[eat 🪰 as unused]", f"[{kind}(!flag)]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    source = "[☕ = 1]\n" + diagram
                    output = io.StringIO()
                    remaining = execute(compile_source(source, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), "yes\n" if matched else "no\n")
                    self.assertEqual(remaining, 0 if kind == "while" and matched else 1)
                    if kind == "while" and matched:
                        output = io.StringIO()
                        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before while body"):
                            execute(compile_source(source.replace("[☕ = 1]", "[☕ = 0]"), experimental_functions=True), output)
                        self.assertEqual(output.getvalue(), "")

    def test_experimental_logical_not_rejects_non_booleans_before_assignment_or_branch(self):
        for operand, message in (
            ("0", "logical not requires a boolean value"), ("1", "logical not requires a boolean value"),
            ('""', "logical not requires a boolean value"), ('"true"', "logical not requires a boolean value"),
            ("missing", "undefined variable: missing"), ("web missing", "undefined variable: missing"),
        ):
            with self.subTest(operand=operand):
                source = f"[☕ = 0]\n[start]→[local opposite = false]→[opposite = !{operand}]→[chirp(opposite)]→[end]"
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index("[opposite = !") + 1)
                self.assertEqual(output.getvalue(), "")
                self.assertIn('[raw] "opposite"=[raw] "false"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if(!{operand})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                source = "[☕ = 0]\n" + diagram
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output)
                row = next(index for index, line in enumerate(source.splitlines(), 1) if "[if(" in line)
                self.assertEqual(caught.exception.diagnostic.row, row)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[row - 1].index("[if(") + 1)
                self.assertEqual(output.getvalue(), "")

    def test_experimental_logical_not_preserves_scopes_self_reference_and_name_collection(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            "[function start]→[n = n == 42]→[n = !n]→[chirp(n)]→[temp = !n]→[chirp(temp)]→"
            "[local flag = true]→[web flag = !flag]→[chirp(flag)]→[chirp(web flag)]→"
            "[local seed = !seed]→[chirp(seed)]→[ghost = true]→[sharedSwitch = !n]→[return]\n"
            'function unused()\n[function start]→[ignored = !"web ghost"]→[seen = !web sharedSwitch]→[return]\n'
            '[start]→[flag = false]→[seed = false]→[local temp = "main"]→[f(42)]→'
            "[chirp(flag)]→[chirp(sharedSwitch)]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.automatic_local_names, {"temp", "ghost"})
        for text in (source, source.replace("web flag = !flag", "🕸 flag = !flag")):
            with self.subTest(shared_form=text):
                output = io.StringIO()
                execute(compile_source(text, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "false\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\nmain\n")
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(compile_source(
                "[☕ = 0]\nfunction f()\n[function start]→[temp = !temp]→[return]\n[start]→[f()]→[end]",
                experimental_functions=True,
            ), io.StringIO())
        output = io.StringIO()
        execute(compile_source(
            "[☕ = 0]\n[start]→[web flag = false]→[local flag = true]→[opposite = ! web flag]→[chirp(opposite)]→[end]",
            experimental_functions=True,
        ), output)
        self.assertEqual(output.getvalue(), "true\n")

    def test_experimental_logical_not_rechecks_updated_boolean_in_loop(self):
        body = '[start]→[ready = false]→[while(!ready)]─[true]→[chirp("tick")]→[ready = true]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "tick\n")

    def test_experimental_logical_not_validates_syntax_and_keeps_normal_mode(self):
        for expression in ("!", "!!true", "!(true)", "!(1 == 1 ==)", "!true == false", "!true + 1", '!toString("a")', r'!"bad\q"'):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[opposite = {expression}]→[end]", experimental_functions=True)
                diagram = _eat_map("unused", "[end]", "[end]")
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({expression})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                with self.assertRaises(CompileError):
                    compile_source("[☕ = 0]\n" + diagram, experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[opposite = !true]→[end]")
        diagram = _eat_map("unused", "[end]", "[end]")
        diagram = diagram.replace("[eat 🪰 as unused]", "[if(!true)]")
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaisesRegex(CompileError, "unsupported if condition"):
            compile_source("[☕ = 0]\n" + diagram)
        for experimental in (False, True):
            output = io.StringIO()
            execute(compile_source(
                '[☕ = 0]\n[start]→[not = 7]→[chirp(not)]→[chirp("!true")]→[end]',
                experimental_functions=experimental,
            ), output)
            self.assertEqual(output.getvalue(), "7\n!true\n")

    def test_experimental_logical_not_results_are_not_numbers_and_require_separate_boxes(self):
        for following, message in (
            ("[number = opposite + 1]", "addition requires numeric values"),
            ("[number = toNumber(opposite)]", "toNumber requires"),
        ):
            with self.subTest(following=following):
                source = (
                    "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                    f"[start]→[opposite = !false]→{following}→[end]"
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), io.StringIO())
        output = io.StringIO()
        execute(
            compile_source(
                '[☕ = 0]\n[start]→[text = toString(!true)]→[chirp(text)]→[end]',
                experimental_functions=True,
            ),
            output,
        )
        self.assertEqual(output.getvalue(), "false\n")

    def test_experimental_logical_not_can_negate_logical_expressions(self):
        source = (
            "[☕ = 0]\n[start]→"
            "[opposite = !((true) && (false))]→"
            "[chirp(opposite)]→"
            "[chirp(!((false) || (true)))]→"
            "[chirp(toString(!((true) && (false))))]→"
            "[matched = !((false) && (missing)) == true]→"
            "[chirp(matched)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\ntrue\n")

        diagram = _eat_map(
            "unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]',
            before="[flag = false]→",
        )
        diagram = diagram.replace("[eat 🪰 as unused]", "[if(!((true) && (false)))]")
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

        body = (
            "[start]→[flag = false]→"
            "[while(!((flag) && (true)))]─[true]→"
            '[chirp("tick")]→[flag = true]┘'
        )
        left, right = body.index("[while"), len(body) - 1
        loop = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(loop, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "tick\n")

        with self.assertRaisesRegex(CompileError, "length expects exactly one supported argument"):
            compile_source(
                '[☕ = 0]\n[start]→[result = !((false) && (length("x", "y") == 1))]→[end]',
                experimental_functions=True,
            )
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[result = !((true) && (missing))]→[end]',
                    experimental_functions=True,
                ),
                io.StringIO(),
            )
        with self.assertRaises(CompileError):
            compile_source(source, experimental_functions=False)
        example = ROOT / "examples" / "input_logic_not.dso"
        output = io.StringIO()
        execute(
            compile_source(example.read_text(encoding="utf-8"), experimental_functions=True),
            output,
        )
        self.assertEqual(output.getvalue(), "true\nfalse\n")

    def test_experimental_logical_not_example_runs_and_steps_with_input(self):
        path = ROOT / "examples" / "input_not.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "false\nfly found\n"),
            ("first fly", "false\nfly found\n"), ("flyfly\n", "false\nfly found\n"),
            ("あ fly\n", "false\nfly found\n"), ("FLY\n", "true\nno fly\n"),
            ("coffee\n", "true\nno fly\n"), ("\n", "true\nno fly\n"),
            ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn("if(!found)", result.stdout)
                    self.assertIn("missing = !found", result.stdout)
                else:
                    self.assertEqual(result.stdout, "false\nfly found\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "false\nfly found\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("found=true", result.stderr)
        self.assertIn("missing=false", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_comparison_assignment_returns_typed_boolean_values(self):
        for expression, expected in (
            ('"coffee" == "coffee"', "true"), ('"coffee" != "Coffee"', "true"),
            ('"coffee" == "Coffee"', "false"), ('"" == ""', "true"),
            ('"10" < "2"', "true"), ('"a" <= "a"', "true"),
            ('"b" > "a"', "true"), ('"a" >= "b"', "false"),
            ('41 < 42', "true"), ('42 >= 42', "true"), ('42 != 42', "false"),
            ('"42" == 42', "false"), ('true == 1', "false"),
            ('false != 0', "true"), ('true == true', "true"),
            (r'"e\u{301}" == "\u{E9}"', "false"),
            (r'"\u{10000}" > "\u{E000}"', "true"),
            ('"a==b,<c" == "a==b,<c"', "true"),
            (r'"a\"b\\c" == "a\"b\\c"', "true"),
        ):
            with self.subTest(expression=expression):
                source = (
                    f'[☕ = 0]\n[start]→[matched = {expression}]→[copy = matched]→[chirp(copy)]→'
                    '[text = toString(matched)]→[chirp(text)]→[valid = canConvertToNumber(matched)]→[chirp(valid)]→[end]'
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), f"{expected}\n{expected}\nfalse\n")
        output = io.StringIO()
        execute(compile_source(
            '[☕ = 0]\n[start]→[text = "a"]→[matched = text == "a"]→[text = "b"]→[chirp(matched)]→[chirp(text)]→[end]',
            experimental_functions=True,
        ), output)
        self.assertEqual(output.getvalue(), "true\nb\n")

    def test_experimental_comparison_assignment_fails_before_updating_destination(self):
        for expression, message in (
            ('"42" < 42', "comparison requires a numeric value or two strings"),
            ('true >= false', "comparison requires a numeric value or two strings"),
            ('missing == other', "undefined variable: missing"),
            ('"a" != missing', "undefined variable: missing"),
            ('web missing == "a"', "undefined variable: missing"),
        ):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[local matched = false]→[matched = {expression}]→[chirp("not reached")]→[end]'
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[matched = {expression}]") + 1)
                self.assertEqual(output.getvalue(), "")
                self.assertIn('[raw] "matched"=[raw] "false"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_comparison_assignment_preserves_scopes_and_shared_self_reference(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[n = n == 42]→[temp = n == true]→[chirp(temp)]→'
            '[local marker = "local"]→[web marker = marker == "shared"]→[chirp(marker)]→[chirp(web marker)]→'
            '[local seed = seed == "shared"]→[chirp(seed)]→'
            '[ghost = "local"]→[literal = "web ghost" == web text]→[chirp(literal)]→[return]\n'
            'function unused()\n[function start]→[seen = "web ghost" == web text]→[return]\n'
            '[start]→[marker = "shared"]→[seed = "shared"]→[text = "web ghost"]→'
            '[local temp = "main"]→[f(42)]→[chirp(marker)]→[chirp(temp)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.automatic_local_names, {"temp", "ghost", "literal"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "true\nlocal\ntrue\ntrue\ntrue\ntrue\nmain\n")
        output = io.StringIO()
        execute(compile_source(source.replace("web marker =", "🕸 marker ="), experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nlocal\ntrue\ntrue\ntrue\ntrue\nmain\n")
        source = '[☕ = 0]\nfunction f()\n[function start]→[temp = temp == true]→[return]\n[start]→[f()]→[end]'
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_comparison_assignment_controls_rechecked_boolean_loops(self):
        body = '[start]→[text = "a"]→[matched = text < "b"]→[while(matched)]─[true]→[chirp(text)]→[text = "b"]→[matched = text < "b"]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "a\n")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before while body"):
            execute(compile_source(source.replace("[☕ = 1]", "[☕ = 0]"), experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_comparison_chirp_outputs_boolean(self):
        source = (
            '[☕ = 0]\n[start]→[chirp(1 == 1)]→[chirp("coffee" < "fly")]→'
            '[chirp("a" != "b")]→[chirp(true == 1)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ntrue\ntrue\nfalse\n")
        with self.assertRaisesRegex(RuntimeError_, "comparison requires a numeric value or two strings"):
            execute(compile_source('[☕ = 0]\n[start]→[chirp("42" < 42)]→[end]', experimental_functions=True), io.StringIO())
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[chirp("coffee" == "coffee")]→[end]')
        path = ROOT / "examples" / "input_compare_chirp.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\n")

    def test_experimental_logical_not_can_be_chirped_directly(self):
        source = (
            '[☕ = 0]\n[start]→[flag = false]→[chirp(!flag)]→'
            '[chirp(!containsText("coffee", "tea"))]→'
            '[chirp(!(1 == 1))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ntrue\nfalse\n")
        with self.assertRaises(CompileError):
            compile_source(source)
        path = ROOT / "examples" / "input_not_chirp.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\ntrue\n")

    def test_experimental_negated_comparison_works_across_expression_surfaces(self):
        source = (
            '[☕ = 0]\n[start]→'
            '[not_seven = !(length("coffee") == 7)]→[chirp(not_seven)]→'
            '[chirp(!(length("coffee") == 6))]→'
            '[chirp((!(length("coffee") == 7)) && (true))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\n")

        invalid_source = (
            '[☕ = 0]\nfunction compare(value) returns\n'
            '[function start]→[return value > "coffee"]\n'
            '[start]→[chirp(compare(4))]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(
            RuntimeError_, "comparison requires a numeric value or two strings",
        ):
            execute(compile_source(invalid_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_functions_can_return_comparisons_with_function_calls(self):
        source = (
            "[☕ = 0]\n"
            "function echo(value) returns\n"
            "[function start]→[return value]\n"
            "function is_above(value, limit) returns\n"
            "[function start]→[return (echo(value)) > limit]\n"
            "function is_above_with_parenthesized_argument(value, limit) returns\n"
            "[function start]→[return echo((value)) > limit]\n"
            "function is_below(value, limit) returns\n"
            "[function start]→[return limit < (echo(value))]\n"
            "function is_parenthesized_above(value, limit) returns\n"
            "[function start]→[return ((echo(value) > limit))]\n"
            "function is_not_parenthesized_above(value, limit) returns\n"
            "[function start]→[return !((echo(value) > limit))]\n"
            "function is_not_above(value, limit) returns\n"
            "[function start]→[return !(echo(value) > limit)]\n"
            "function has_minimum_length(text, minimum) returns\n"
            "[function start]→[return ((length(text)) > minimum)]\n"
            "function is_within_maximum_length(text, maximum) returns\n"
            "[function start]→[return maximum >= (length(text))]\n"
            "function has_minimum_length_with_offset(text, minimum) returns\n"
            "[function start]→[return (length(text) + 1) >= minimum]\n"
            "function is_sum_equal(value, total) returns\n"
            "[function start]→[return (value + 1) == total]\n"
            "function is_coffee_word(text) returns\n"
            '[function start]→[return ("co" + text) == "coffee"]\n'
            "function bump() returns\n"
            "[function start]→[web count = web count + 1]→[return web count]\n"
            "function was_less_before_bump() returns\n"
            "[function start]→[return web count < bump()]\n"
            "[start]→[chirp(is_above(4, 3))]→"
            "[chirp(is_above_with_parenthesized_argument(4, 3))]→"
            "[chirp(is_above(2, 3))]→"
            "[chirp(is_below(4, 3))]→[chirp(is_not_above(2, 3))]→"
            "[chirp(is_parenthesized_above(4, 3))]→"
            "[chirp(is_not_parenthesized_above(2, 3))]→"
            "[web count = 0]→[chirp(was_less_before_bump())]→[chirp(web count)]→"
            '[chirp(has_minimum_length("coffee", 3))]→'
            '[chirp(is_within_maximum_length("tea", 3))]→'
            '[chirp(has_minimum_length_with_offset("coffee", 7))]→'
            '[chirp(is_sum_equal(2, 3))]→'
            '[chirp(is_coffee_word("ffee"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\ntrue\nfalse\ntrue\ntrue\ntrue\ntrue\ntrue\n1\ntrue\ntrue\ntrue\ntrue\ntrue\n",
        )

        for invalid_source, message in (
            (
                "[☕ = 0]\nfunction compare() returns\n"
                "[function start]→[return missing() > 0]\n"
                "[start]→[chirp(compare())]→[end]",
                "undefined function: missing",
            ),
            (
                "[☕ = 0]\nfunction notify()\n"
                "[function start]→[return]\n"
                "function compare() returns\n"
                "[function start]→[return notify() > 0]\n"
                "[start]→[chirp(compare())]→[end]",
                "function notify does not return a value",
            ),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

        invalid_comparison = (
            '[☕ = 0]\nfunction echo() returns\n'
            '[function start]→[return 1]\n'
            'function compare() returns\n'
            '[function start]→[return echo() > "coffee"]\n'
            '[start]→[chirp(compare())]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(
            RuntimeError_, "comparison requires a numeric value or two strings",
        ):
            execute(compile_source(invalid_comparison, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_functions_can_return_logical_results(self):
        source = (
            "[☕ = 0]\n"
            "function is_in_range(value, low, high) returns\n"
            "[function start]→[return (value >= low) && (value <= high)]\n"
            "function is_outside_range(value, low, high) returns\n"
            "[function start]→[return (value < low) || (value > high)]\n"
            "function is_not_in_range(value, low, high) returns\n"
            "[function start]→[return !((value >= low) && (value <= high))]\n"
            "function invert(value) returns\n"
            "[function start]→[return !value]\n"
            "function short_circuit() returns\n"
            '[function start]→[return (false) && (1 > "coffee")]\n'
            "[start]→[chirp(is_in_range(5, 1, 10))]→[chirp(is_in_range(0, 1, 10))]→"
            "[chirp(is_outside_range(0, 1, 10))]→[chirp(is_outside_range(5, 1, 10))]→"
            "[chirp(is_not_in_range(0, 1, 10))]→[chirp(invert(false))]→"
            "[chirp(short_circuit())]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\nfalse\ntrue\ntrue\nfalse\n")

    def test_experimental_functions_can_return_builtin_results(self):
        source = (
            "[☕ = 0]\n"
            "function has_coffee(value) returns\n"
            '[function start]→[return containsText(value, "coffee")]\n'
            "function lacks_coffee(value) returns\n"
            '[function start]→[return !containsText(value, "coffee")]\n'
            "function clean(value) returns\n"
            "[function start]→[return trim(value)]\n"
            "function measure(value) returns\n"
            "[function start]→[return length(value)]\n"
            "function parse_and_increment(value) returns\n"
            "[function start]→[return toNumber(value) + 1]\n"
            "function parse_parenthesized_argument(value) returns\n"
            "[function start]→[return toNumber((value))]\n"
            "function parenthesized_value(value) returns\n"
            "[function start]→[return ((value))]\n"
            "function parenthesized_builtin(value) returns\n"
            "[function start]→[return (toNumber(value))]\n"
            "function parenthesized_expression(value) returns\n"
            "[function start]→[return (toNumber(value) + 1)]\n"
            "function parenthesized_predicate(value) returns\n"
            '[function start]→[return (containsText(value, "coffee"))]\n'
            '[start]→[chirp(has_coffee("coffee mug"))]→[chirp(has_coffee("tea"))]→'
            '[chirp(lacks_coffee("tea"))]→[chirp(lacks_coffee("coffee"))]→'
            '[chirp(clean("  spider  "))]→[chirp(measure("spider"))]→'
            '[chirp(parse_and_increment("41"))]→[chirp(parenthesized_value("spider"))]→'
            '[chirp(parenthesized_builtin("42"))]→[chirp(parenthesized_expression("42"))]→'
            '[chirp(parenthesized_predicate("coffee mug"))]→'
            '[chirp(parse_parenthesized_argument("42"))]→[chirp(toNumber(("42")))]→'
            '[local parenthesized_builtin_result = toNumber(("42"))]→'
            '[chirp(parenthesized_builtin_result)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\nfalse\ntrue\nfalse\nspider\n6\n42\nspider\n42\n43\ntrue\n42\n42\n42\n",
        )

    def test_experimental_functions_can_return_another_function_result(self):
        source = (
            "[☕ = 0]\n"
            "function echo(value) returns\n"
            "[function start]→[return value]\n"
            "function increment(value, amount = 1) returns\n"
            "[function start]→[return value + amount]\n"
            "function relay(value) returns\n"
            "[function start]→[return echo(value)]\n"
            "function relay_parenthesized_argument(value) returns\n"
            "[function start]→[return echo((value))]\n"
            "function relay_increment(value) returns\n"
            "[function start]→[return increment(value)]\n"
            "function relay_again(value) returns\n"
            "[function start]→[return relay(value)]\n"
            "function relay_parenthesized(value) returns\n"
            "[function start]→[return ((relay(value)))]\n"
            "function invert(value) returns\n"
            "[function start]→[return !(relay(value))]\n"
            "[start]→[local parenthesized_assigned = relay((42))]→"
            "[chirp(parenthesized_assigned)]→[chirp(relay_again(42))]→"
            "[chirp(relay_parenthesized((42)))]→"
            "[chirp(relay_parenthesized_argument((42)))]→"
            "[chirp(relay_increment(41))]→"
            '[chirp(relay("spider"))]→[chirp(relay(true))]→'
            "[chirp(invert(true))]→[chirp(invert(false))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "42\n42\n42\n42\n42\nspider\ntrue\nfalse\ntrue\n")

        invalid_negation = (
            "[☕ = 0]\nfunction numeric() returns\n"
            "[function start]→[return 1]\n"
            "function invert() returns\n"
            "[function start]→[return !numeric()]\n"
            "[start]→[chirp(invert())]→[end]"
        )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "logical not requires a boolean value"):
            execute(compile_source(invalid_negation, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

        for invalid_source, message in (
            (
                "[☕ = 0]\nfunction relay() returns\n"
                "[function start]→[return absent()]\n"
                "[start]→[chirp(relay())]→[end]",
                "undefined function: absent",
            ),
            (
                "[☕ = 0]\nfunction notify()\n"
                "[function start]→[return]\n"
                "function relay() returns\n"
                "[function start]→[return notify()]\n"
                "[start]→[chirp(relay())]→[end]",
                "function notify does not return a value",
            ),
            (
                "[☕ = 0]\nfunction echo(value) returns\n"
                "[function start]→[return value]\n"
                "function relay() returns\n"
                "[function start]→[return echo()]\n"
                "[start]→[chirp(relay())]→[end]",
                "expects 1 arguments; got 0",
            ),
            (
                "[☕ = 0]\nfunction echo(value) returns\n"
                "[function start]→[return value]\n"
                "function relay() returns\n"
                "[function start]→[return echo(absent())]\n"
                "[start]→[chirp(relay())]→[end]",
                "undefined function: absent",
            ),
            (
                "[☕ = 0]\nfunction notify()\n"
                "[function start]→[return]\n"
                "function echo(value) returns\n"
                "[function start]→[return value]\n"
                "function relay() returns\n"
                "[function start]→[return echo(notify())]\n"
                "[start]→[chirp(relay())]→[end]",
                "function notify does not return a value",
            ),
            (
                "[☕ = 0]\nfunction echo(value) returns\n"
                "[function start]→[return value]\n"
                "function relay() returns\n"
                "[function start]→[return echo(echo())]\n"
                "[start]→[chirp(relay())]→[end]",
                "expects 1 arguments; got 0",
            ),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

        nested_argument = (
            ROOT / "examples" / "nested_function_arguments.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(
            compile_source(nested_argument, experimental_functions=True),
            output,
        )
        self.assertEqual(output.getvalue(), "42\n3\n2\ntrue\nready\n5\ntrue\ntrue\n4\n")
        value_expressions = (
            ROOT / "examples" / "function_value_expressions.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(
            compile_source(value_expressions, experimental_functions=True),
            output,
        )
        self.assertEqual(output.getvalue(), "3\n34\n5!\n1\n8\n11!\n19\n13\n14\n13\n")

        invalid_expressions = (
            (
                "[☕ = 0]\n[start]→[answer = absent() + 1]→[end]",
                "undefined function: absent",
            ),
            (
                "[☕ = 0]\nfunction empty()\n"
                "[function start]→[return]\n"
                "[start]→[answer = empty() + 1]→[end]",
                "function empty does not return a value",
            ),
            (
                "[☕ = 0]\nfunction identity(value) returns\n"
                "[function start]→[return value]\n"
                "[start]→[answer = identity() + 1]→[end]",
                "expects 1 arguments; got 0",
            ),
            (
                "[☕ = 0]\n[start]→[length(absent())]→[end]",
                "undefined function: absent",
            ),
        )
        for invalid_source, message in invalid_expressions:
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

        comparison_expression = (
            "[☕ = 0]\nfunction inner() returns\n"
            "[function start]→[return 1]\n"
            "[start]→[answer = inner() + 1 > 0]→[chirp(answer)]→[end]"
        )
        with self.subTest(source=comparison_expression):
            output = io.StringIO()
            execute(
                compile_source(comparison_expression, experimental_functions=True),
                output,
            )
            self.assertEqual(output.getvalue(), "true\n")

        prefix = "[start]→"
        condition = '[if(!(length("coffee") == 7))]'
        branch = (
            "[☕ = 0]\n"
            + f'{prefix}{condition}─[true]→[chirp("yes")]→[end]\n'
        )
        column = len(prefix)
        branch += " " * column + "│\n" + " " * column + "[false]\n"
        branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

        body = (
            "[start]→[count = 0]→[while(!(count == 2))]─[true]→"
            "[chirp(count)]→[count = count + 1]┘"
        )
        left, right = body.index("[while"), len(body) - 1
        loop = (
            "[☕ = 2]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(loop, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "0\n1\n")

        with self.assertRaisesRegex(RuntimeError_, "comparison requires a numeric value or two strings"):
            execute(
                compile_source('[☕ = 0]\n[start]→[chirp(!(true < 1))]→[end]', experimental_functions=True),
                io.StringIO(),
            )
        for expression in ("!(true)", "!(1 == 1 ==)", "!true == false"):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(
                        f"[☕ = 0]\n[start]→[result = {expression}]→[end]",
                        experimental_functions=True,
                    )
        path = ROOT / "examples" / "input_compare_not.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\ntrue\n")

    def test_experimental_builtin_calls_in_comparison_operands(self):
        source = (
            '[☕ = 0]\n[start]→[chirp((length("coffee")) == 6)]→'
            '[chirp(6 == (length("coffee")))]→'
            '[chirp((length("coffee") == 6))]→'
            '[chirp(trim(" coffee ") == "coffee")]→'
            '[chirp(findText("coffee", "fee") == 3)]→'
            '[chirp(toNumber("42") == 42)]→'
            '[chirp(toString(42) == "42")]→'
            '[chirp(containsText("coffee", "fee") == true)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n")
        logical = (
            '[☕ = 0]\n[start]→[chirp((length("coffee") > 0) && '
            '(containsText("coffee", "fee")))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(logical, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n")
        assignment = (
            '[☕ = 0]\n[start]→[matched = ((length("coffee") == 6))]→'
            '[chirp(matched)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(assignment, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n")
        prefix = "[start]→"
        branch = (
            "[☕ = 0]\n"
            + f'{prefix}[if(((length("coffee")) > 0))]─[true]→[chirp("yes")]→[end]\n'
        )
        column = len(prefix)
        branch += " " * column + "│\n" + " " * column + "[false]\n"
        branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")
        while_body = (
            '[start]→[text = "a"]→[while((length(text) > 0))]'
            '─[true]→[chirp(text)]→[text = ""]┘'
        )
        left, right = while_body.index("[while"), len(while_body) - 1
        while_source = (
            "[☕ = 1]\n"
            + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n"
            + while_body + "\n"
            + " " * left + "│\n"
            + " " * left + "[false]\n"
            + " " * left + "↓\n"
            + " " * left + "[end]"
        )
        output = io.StringIO()
        remaining_caffeine = execute(
            compile_source(while_source, experimental_functions=True), output,
        )
        self.assertEqual(output.getvalue(), "a\n")
        self.assertEqual(remaining_caffeine, 0)
        invalid_arity = (
            '[☕ = 0]\n[start]→[ok = (length("x", "y")) == 1]→[end]'
        )
        with self.assertRaisesRegex(CompileError, "length expects exactly one supported argument"):
            compile_source(invalid_arity, experimental_functions=True)
        invalid_type = '[☕ = 0]\n[start]→[chirp((trim(42)) == "")]→[end]'
        with self.assertRaisesRegex(RuntimeError_, "trim requires a string"):
            execute(compile_source(invalid_type, experimental_functions=True), io.StringIO())
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[chirp(length("coffee") == 6)]→[end]')
        output = io.StringIO()
        execute(
            compile_source('[☕ = 0]\n[start]→[chirp(length("coffee"))]→[end]', experimental_functions=True),
            output,
        )
        self.assertEqual(output.getvalue(), "6\n")
        path = ROOT / "examples" / "input_compare_builtin.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\ntrue\ntrue\n")

    def test_experimental_builtin_calls_can_be_chirped_directly(self):
        source = (
            '[☕ = 0]\n[start]→[chirp(length("coffee"))]→'
            '[chirp(trim(" coffee "))]→[chirp(toNumber("42"))]→'
            '[chirp(containsText("coffee", "fee"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\ncoffee\n42\ntrue\n")
        with self.assertRaises(CompileError):
            compile_source(source)
        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[chirp(length("coffee", "fly"))]→[end]',
                experimental_functions=True,
            )
        with self.assertRaisesRegex(RuntimeError_, "trim requires a string"):
            execute(
                compile_source('[☕ = 0]\n[start]→[chirp(trim(42))]→[end]', experimental_functions=True),
                io.StringIO(),
            )
        path = ROOT / "examples" / "input_builtin_chirp.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "6\ncoffee\ntrue\n")

    def test_experimental_builtin_arguments_accept_comparisons(self):
        source = (
            "[☕ = 0]\n[start]→[chirp(toString(1 == 1))]→"
            "[chirp(canConvertToNumber(1 != 2))]→"
            "[chirp(toString(toString(1 + 1 == 2)))]→"
            "[chirp(startsWith(toString(1 == 1), \"tr\"))]→"
            "[chirp(toString(2 < 1 < true))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\ntrue\nfalse\n")

        example = ROOT / "examples" / "input_builtin_comparison.dso"
        example_output = io.StringIO()
        execute(
            compile_source(example.read_text(encoding="utf-8"), experimental_functions=True),
            example_output,
        )
        self.assertEqual(example_output.getvalue(), "true\nfalse\ntrue\n")

        shared_output = io.StringIO()
        execute(
            compile_source(
                "[☕ = 0]\n[start]→[web ready = true]→"
                "[chirp(toString(web ready == true))]→[end]",
                experimental_functions=True,
            ),
            shared_output,
        )
        self.assertEqual(shared_output.getvalue(), "true\n")

        with self.assertRaisesRegex(RuntimeError_, "length requires a string"):
            execute(
                compile_source(
                    "[☕ = 0]\n[start]→[chirp(length(1 == 1))]→[end]",
                    experimental_functions=True,
                ),
                io.StringIO(),
            )
        for expression in ("toString(1 ==)", "toString(1 + == 2)"):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(
                        f"[☕ = 0]\n[start]→[chirp({expression})]→[end]",
                        experimental_functions=True,
                    )

    def test_experimental_builtin_arguments_accept_not_expressions(self):
        source = (
            "[☕ = 0]\n[start]→[ready = true]→"
            "[chirp(toString(!ready))]→"
            "[chirp(toString(!(1 == 1)))]→"
            "[chirp(toString(!containsText(\"coffee\", \"tea\")))]→"
            "[chirp(toString(!(2 < 1 < true)))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\nfalse\ntrue\ntrue\n")

        example = ROOT / "examples" / "input_builtin_not.dso"
        example_output = io.StringIO()
        execute(
            compile_source(example.read_text(encoding="utf-8"), experimental_functions=True),
            example_output,
        )
        self.assertEqual(example_output.getvalue(), "false\nfalse\ntrue\n")

        with self.assertRaisesRegex(RuntimeError_, "logical not requires a boolean value"):
            execute(
                compile_source(
                    "[☕ = 0]\n[start]→[chirp(toString(!1))]→[end]",
                    experimental_functions=True,
                ),
                io.StringIO(),
            )
        for expression in ("!(1 ==)", "!toString(\"true\")", "!!true"):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(
                        f"[☕ = 0]\n[start]→[chirp(toString({expression}))]→[end]",
                        experimental_functions=True,
                    )

    def test_experimental_builtin_arguments_accept_logical_expressions(self):
        source = (
            "[☕ = 0]\n[start]→"
            "[chirp(toString((1 < 2) && (2 < 3)))]→"
            "[chirp(toString((false) || (true) && (false)))]→"
            "[chirp(toString((false) && (toNumber(\"bad\") == 0)))]→"
            "[chirp(toString((true) || (!containsText(42, \"tea\"))))]→"
            "[chirp(toString(((true) || (false)) && (true)))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\nfalse\ntrue\ntrue\n")

        example = ROOT / "examples" / "input_builtin_logic.dso"
        example_output = io.StringIO()
        execute(
            compile_source(example.read_text(encoding="utf-8"), experimental_functions=True),
            example_output,
        )
        self.assertEqual(example_output.getvalue(), "true\ntrue\n")

        shared_output = io.StringIO()
        execute(
            compile_source(
                "[☕ = 0]\n[start]→[web ready = true]→"
                "[shown = toString((web ready) && (true))]→[chirp(shown)]→[end]",
                experimental_functions=True,
            ),
            shared_output,
        )
        self.assertEqual(shared_output.getvalue(), "true\n")

        with self.assertRaises(RuntimeError_):
            execute(
                compile_source(
                    "[☕ = 0]\n[start]→[chirp(toString((1) && (false)))]→[end]",
                    experimental_functions=True,
                ),
                io.StringIO(),
            )
        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[chirp(toString((false) && (length("x", "y") == 1)))]→[end]',
                experimental_functions=True,
            )

    def test_experimental_comparisons_accept_logical_expression_values(self):
        source = (
            "[☕ = 0]\n[start]→"
            "[matched = ((true) && (false)) == false]→"
            "[chirp(matched)]→"
            "[chirp(toString(((true) && (false)) == false))]→"
            "[chirp(toString(((true) || (false)) == true))]→"
            "[chirp(toString(((false) && (missing)) == false))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ntrue\ntrue\ntrue\n")

        prefix = "[start]→"
        condition = "[if(((true) && (false)) == false)]"
        branch = (
            "[☕ = 0]\n"
            + f'{prefix}{condition}─[true]→[chirp("yes")]→[end]\n'
        )
        column = len(prefix)
        branch += " " * column + "│\n" + " " * column + "[false]\n"
        branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

        body = (
            "[start]→[flag = false]→"
            '[while(((true) && (false)) == flag)]─[true]→'
            '[chirp("while")]→[flag = true]┘'
        )
        left, right = body.index("[while"), len(body) - 1
        loop = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(loop, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "while\n")

    def test_experimental_nested_value_builtins_can_be_chirped(self):
        source = (
            '[☕ = 0]\n[start]→[chirp(length(trim(" coffee ")))]→'
            '[chirp(findText(replace("a,b", ",", ""), "b"))]→'
            '[chirp(containsText(trim(" coffee "), "fee"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\n1\ntrue\n")

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[chirp(length(trim("coffee", "fly")))]→[end]',
                experimental_functions=True,
            )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "trim requires a string"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[chirp(length(trim(42)))]→[end]',
                    experimental_functions=True,
                ),
                output,
            )
        self.assertEqual(output.getvalue(), "")

        path = ROOT / "examples" / "input_builtin_nested_chirp.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "6\n1\ntrue\n")

    def test_experimental_nested_builtins_work_in_comparisons_and_conditions(self):
        source = (
            '[☕ = 0]\n[start]→[chirp(length(trim(" coffee ")) == 6)]→'
            '[size = length(trim(" coffee "))]→[chirp(size)]→'
            '[matched = length(trim(" coffee ")) > 0]→[chirp(matched)]→'
            '[found = containsText(trim(" coffee "), "fee")]→[chirp(found)]→'
            '[chirp((length(trim(" coffee ")) > 0) && '
            '(findText(replace("a,b", ",", ""), "b") == 1))]→'
            '[chirp(!(length(trim(" coffee ")) == 0))]→'
            '[chirp(!containsText(trim(" coffee "), "tea"))]→'
            '[chirp((3 < 2) && (length(trim(42)) > 0))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n6\ntrue\ntrue\ntrue\ntrue\ntrue\nfalse\n")

        for condition in (
            '[if(length(trim(" coffee ")) > 0)]',
            '[if(containsText(trim(" coffee "), "fee"))]',
        ):
            prefix = "[start]→"
            branch = "[☕ = 0]\n" + f'{prefix}{condition}─[true]→[chirp("yes")]→[end]\n'
            column = len(prefix)
            branch += " " * column + "│\n" + " " * column + "[false]\n"
            branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
            output = io.StringIO()
            execute(compile_source(branch, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), "yes\n")

        body = (
            '[start]→[text = " x "]→[while(length(trim(text)) > 0)]─[true]→'
            '[chirp(text)]→[text = replace(text, "x", "")]┘'
        )
        left, right = body.index("[while"), len(body) - 1
        loop = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(loop, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), " x \n")

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[chirp(length(trim("coffee", "x")) > 0)]→[end]',
                experimental_functions=True,
            )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "trim requires a string"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[chirp(length(trim(42)) > 0)]→[end]',
                    experimental_functions=True,
                ),
                output,
            )
        self.assertEqual(output.getvalue(), "")

        path = ROOT / "examples" / "input_compare_nested_builtin.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\ntrue\n")

    def test_experimental_chained_comparisons_short_circuit_across_surfaces(self):
        source = (
            '[☕ = 0]\n[start]→[chirp(1 < length("coffee") < 7)]→'
            '[chirp(3 < 2 < trim(42))]→[matched = 1 < 2 < 3]→'
            '[chirp(matched)]→[chirp((1 < 2 < 3) && (true))]→'
            '[chirp(!(1 < 2 < 0))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\ntrue\ntrue\n")

        prefix = "[start]→"
        condition = "[if(1 < 2 < 3)]"
        branch = (
            "[☕ = 0]\n"
            + f'{prefix}{condition}─[true]→[chirp("yes")]→[end]\n'
        )
        column = len(prefix)
        branch += " " * column + "│\n" + " " * column + "[false]\n"
        branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

        body = (
            "[start]→[count = 0]→[while(count < 2 < 3)]─[true]→"
            "[chirp(count)]→[count = count + 1]┘"
        )
        left, right = body.index("[while"), len(body) - 1
        loop = (
            "[☕ = 2]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(loop, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "0\n1\n")

        with self.assertRaisesRegex(RuntimeError_, "comparison requires a numeric value or two strings"):
            execute(
                compile_source('[☕ = 0]\n[start]→[chirp(1 < 2 < true)]→[end]', experimental_functions=True),
                io.StringIO(),
            )
        for expression in ("1 < 2 <", "1 < 2 <= 3 ==", "!(1 < 2 <)"):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(
                        f"[☕ = 0]\n[start]→[result = {expression}]→[end]",
                        experimental_functions=True,
                    )

        path = ROOT / "examples" / "input_compare_chain.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\nfalse\n")

    def test_experimental_comparison_assignment_validates_syntax_reservations_and_gate(self):
        for expression in (
            r'"bad\q" == "a"', r'"a" == "bad\q"', '"a" ==',
            '1 == 1 ==', '"a" + + "b" == "ab"',
            '1 == 1 +', '("a") == "a"',
        ):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[matched = {expression}]→[end]", experimental_functions=True)
        for name in ("true", "replace"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(CompileError, "reserved variable name"):
                    compile_source(f"[☕ = 0]\n[start]→[{name} = 1 == 1]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[matched = 1 == 1]→[end]")
        output = io.StringIO()
        execute(compile_source('[☕ = 0]\n[start]→[chirp("a" == "a")]→[end]', experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n")
        output = io.StringIO()
        execute(compile_source('[☕ = 0]\n[start]→[matched = "a==b"]→[chirp(matched)]→[end]', experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "a==b\n")

    def test_experimental_comparison_operands_can_be_addition_chains(self):
        source = (
            '[☕ = 1]\n[start]→[matched = ("co" + "ffee") == "coffee"]→'
            '[chirp(matched)]→[chirp((1 + 2 + 3) == 6)]→'
            '[chirp(6 == (1 + 2 + 3))]→'
            '[chirp((length("coffee") + 1) == 7)]→'
            '[chirp(toString(4) + "2" == "42")]→'
            '[chirp(0 + 1 < 2 + 1 <= 3)]→[chirp(!(1 + 2 != 3))]→'
            '[chirp((true) && (1 + 2 == 3))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n",
        )

        example = ROOT / "examples" / "input_compare_addition.dso"
        example_output = io.StringIO()
        execute(
            compile_source(example.read_text(encoding="utf-8"), experimental_functions=True),
            example_output,
        )
        self.assertEqual(example_output.getvalue(), "true\ntrue\ntrue\n")

        for condition in (
            '1 + 2 + 3 == 6',
            '(1 + 2 + 3) == 6',
            '"co" + "ffee" == "coffee"',
            '("co" + "ffee") == "coffee"',
            "0 + 1 < 2 + 1 <= 3",
        ):
            with self.subTest(condition=condition):
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({condition})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                result = io.StringIO()
                execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), result)
                self.assertEqual(result.getvalue(), "yes\n")

        while_body = (
            "[start]→[count = 0]→[while((count + 1) <= 3)]"
            "─[true]→[count = count + 1]→[chirp(count)]┘"
        )
        left, right = while_body.index("[while"), len(while_body) - 1
        while_source = (
            "[☕ = 3]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + while_body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        while_output = io.StringIO()
        execute(
            compile_source(while_source, experimental_functions=True),
            while_output,
        )
        self.assertEqual(while_output.getvalue(), "1\n2\n3\n")

        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[chirp("a" + 1 == "a1")]→[end]',
                    experimental_functions=True,
                ),
                io.StringIO(),
            )

    def test_experimental_parenthesized_addition_can_be_assigned_and_chirped(self):
        source = (
            "[☕ = 0]\n[start]→[total = (1 + 2 + 3)]→[chirp(total)]→"
            '[chirp(("co" + "ffee"))]→[chirp((length("coffee") + 1))]→'
            "[chirp((1 + 2) + 3)]→[chirp(1 + (2 + 3))]→"
            '[chirp("a" + ("b" + "c"))]→'
            '[chirp(2 + (length("coffee")))]→'
            "[chirp((1 + (2 + 3)) == 6)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\ncoffee\n7\n6\n6\nabc\n8\ntrue\n")

        for box in (
            "[total = (1)]",
            '[chirp(("coffee"))]',
            "[total = 1 + (2)]",
        ):
            with self.subTest(box=box):
                source = f"[☕ = 0]\n[start]→{box}→[end]"
                with self.assertRaises(CompileError):
                    compile_source(source, experimental_functions=True)

    def test_experimental_parenthesized_addition_is_supported_in_function_arguments_and_returns(self):
        source = (
            "[☕ = 0]\n"
            "function identity(value) returns\n"
            "[function start]→[return value]\n"
            "function add(left, right) returns\n"
            "[function start]→[return (left + right)]\n"
            "function add_grouped(left, right) returns\n"
            "[function start]→[return left + (right + 1)]\n"
            "function length_with_offset(text) returns\n"
            "[function start]→[return (length(text) + 1)]\n"
            "[start]→[chirp(identity((1 + 2 + 3)))]→"
            "[chirp(identity(1 + (2 + 3)))]→"
            '[chirp(identity(("co" + "ffee")))]→'
            "[chirp(add((20 + 1), 21))]→"
            "[chirp(add_grouped(20, 21))]→"
            '[chirp(length_with_offset("coffee"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\n6\ncoffee\n42\n42\n7\n")

    def test_experimental_parenthesized_addition_is_supported_in_function_defaults(self):
        source = (
            '[☕ = 0]\nfunction pick(value = (1 + 2 + 3)) returns\n'
            "[function start]→[return value]\n"
            "function nested(value = 1 + (2 + 3)) returns\n"
            "[function start]→[return value]\n"
            'function greet(name, message = ("Hello, " + (name + "!"))) returns\n'
            "[function start]→[return message]\n"
            '[start]→[chirp(pick())]→[chirp(pick(9))]→[chirp(nested())]→'
            '[chirp(greet("coffee"))]→[chirp(greet("tea", "Welcome!"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\n9\n6\nHello, coffee!\nWelcome!\n")

        for default in ("(1)", "length()"):
            with self.subTest(default=default):
                source = (
                    "[☕ = 0]\nfunction pick(value = "
                    + default
                    + ") returns\n[function start]→[return value]\n"
                    "[start]→[chirp(pick())]→[end]"
                )
                with self.assertRaises(CompileError):
                    compile_source(source, experimental_functions=True)

    def test_experimental_function_defaults_allow_pure_builtin_calls(self):
        source = (ROOT / "examples" / "builtin_function_defaults.dso").read_text(
            encoding="utf-8"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ncoftea66\ntrue\ncoftea66\n")

        invalid_sources = (
            '[☕ = 0]\nfunction describe(text = length(later), later = "x") returns\n'
            "[function start]→[return text]\n[start]→[end]",
        )
        for invalid_source in invalid_sources:
            with self.subTest(invalid_source=invalid_source):
                with self.assertRaises(CompileError):
                    compile_source(invalid_source, experimental_functions=True)

    def test_experimental_function_defaults_allow_user_defined_calls(self):
        source = (ROOT / "examples" / "function_call_defaults.dso").read_text(
            encoding="utf-8"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\n10\n7\n4\nab\nab\nd\nabcd\n")

        invalid_sources = (
            '[☕ = 0]\nfunction outer(value = missing()) returns\n'
            "[function start]→[return value]\n[start]→[end]",
            '[☕ = 0]\nfunction inner(value) returns\n[function start]→[return value]\n'
            'function outer(value = inner()) returns\n[function start]→[return value]\n'
            "[start]→[end]",
            '[☕ = 0]\nfunction inner()\n[function start]→[return]\n'
            'function outer(value = inner()) returns\n[function start]→[return value]\n'
            "[start]→[end]",
            '[☕ = 0]\nfunction inner() returns\n[function start]→[return 1]\n'
            'function outer(value = inner() == 1) returns\n[function start]→[return value]\n'
            "[start]→[end]",
            '[☕ = 0]\nfunction inner(value) returns\n[function start]→[return value]\n'
            'function outer(value = inner(later), later = 1) returns\n'
            "[function start]→[return value]\n[start]→[end]",
            '[☕ = 0]\nfunction inner() returns\n[function start]→[return "x"]\n'
            'function outer(value = toString(inner(1))) returns\n'
            '[function start]→[return value]\n[start]→[end]',
            '[☕ = 0]\nfunction inner()\n[function start]→[return]\n'
            'function outer(value = toString(inner())) returns\n'
            '[function start]→[return value]\n[start]→[end]',
        )
        for invalid_source in invalid_sources:
            with self.subTest(invalid_source=invalid_source):
                with self.assertRaises(CompileError):
                    compile_source(invalid_source, experimental_functions=True)

        omitted_source = source.replace("lazy(7)", "lazy()")
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing"):
            execute(
                compile_source(omitted_source, experimental_functions=True),
                io.StringIO(),
            )

    def test_experimental_function_workflow_example_runs(self):
        source = (ROOT / "examples" / "function_workflow.dso").read_text(
            encoding="utf-8"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "ready\ncoffee\n")

    def test_experimental_function_defaults_allow_nested_parentheses_around_addition(self):
        source = (
            '[☕ = 0]\nfunction pick(value = ((1 + 2 + 3))) returns\n'
            "[function start]→[return value]\n"
            'function greet(name, message = (("Hello, " + name + "!"))) returns\n'
            "[function start]→[return message]\n"
            '[start]→[chirp(pick())]→[chirp(greet("coffee"))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\nHello, coffee!\n")

        invalid_source = (
            "[☕ = 0]\nfunction pick(value = ((1 + 2 + 3)) returns\n"
            "[function start]→[return value]\n"
            "[start]→[chirp(pick())]→[end]"
        )
        with self.assertRaises(CompileError):
            compile_source(invalid_source, experimental_functions=True)

    def test_experimental_comparison_assignment_booleans_remain_boolean_in_functions(self):
        for following, message in (
            ("[number = matched + 1]", "addition requires numeric values"),
            ("[number = toNumber(matched)]", "toNumber requires"),
        ):
            with self.subTest(following=following):
                source = (
                    "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                    f"[start]→[matched = 1 == 1]→{following}→[end]"
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), io.StringIO())
        source = (
            "[☕ = 0]\nfunction f(value) returns\n[function start]→[return value]\n"
            "[start]→[matched = 1 == 1]→[result = f(matched)]→[chirp(result)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n")

    def test_experimental_comparison_assignment_example_runs_and_steps_with_input(self):
        path = ROOT / "examples" / "input_compare_value.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "true\nmatch found\n"),
            ("first fly", "true\nmatch found\n"), ("First fly\n", "false\nno match\n"),
            ("first coffee\n", "false\nno match\n"), ("\n", "false\nno match\n"),
            ("🕷️\n", "false\nno match\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('matched = food == "first fly"', result.stdout)
                else:
                    self.assertEqual(result.stdout, "true\nmatch found\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\nmatch found\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("matched=true", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_scalar_comparison_exact_equality_and_order(self):
        for condition, expected in (
            ('"coffee" == "coffee"', True), ('"coffee" != "Coffee"', True),
            ('"coffee" == "Coffee"', False), ('"" == ""', True),
            ('"" < "a"', True), ('"a" < "aa"', True), ('"Z" < "a"', True),
            ('"10" < "2"', True), ('"10" > "2"', False),
            ('"a" <= "a"', True), ('"a" >= "a"', True), ('"b" > "a"', True),
            ('"a" >= "b"', False), ('"b" <= "a"', False),
            (r'"\u{10000}" > "\u{E000}"', True),
            (r'"e\u{301}" == "\u{E9}"', False),
            (r'"\u{1F577}" == "\u{1F577}\u{FE0F}"', False),
            ('"a==b,<c" == "a==b,<c"', True),
            (r'"a\"b\\c" == "a\"b\\c"', True),
            ('"42" == 42', False), ('42 != "42"', True),
            ('true == 1', False), ('false == 0', False),
            ('true != 1', True), ('true == true', True),
            ('false != true', True), ('true == "true"', False),
            ('42 == 42', True), ('41 < 42', True),
        ):
            with self.subTest(condition=condition):
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({condition})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                output = io.StringIO()
                self.assertEqual(execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output), 0)
                self.assertEqual(output.getvalue(), "yes\n" if expected else "no\n")

    def test_experimental_scalar_comparison_reports_type_and_name_errors_at_condition(self):
        for condition, message in (
            ('"42" < 42', "condition requires a numeric value or two strings"),
            ('42 >= "42"', "condition requires a numeric value or two strings"),
            ('true < true', "condition requires a numeric value or two strings"),
            ('false <= 0', "condition requires a numeric value or two strings"),
            ('"a" > false', "condition requires a numeric value or two strings"),
            ('missing == other', "undefined variable: missing"),
            ('"a" != missing', "undefined variable: missing"),
            ('web missing == "a"', "undefined variable: missing"),
        ):
            with self.subTest(condition=condition):
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({condition})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                source = "[☕ = 0]\n" + diagram
                program = compile_source(source, experimental_functions=True)
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(program, output, observation=observation)
                row = next(index for index, line in enumerate(source.splitlines(), 1) if f"[if({condition})]" in line)
                self.assertEqual(caught.exception.diagnostic.row, row)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[row - 1].index("[if(") + 1)
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_scalar_comparison_rechecks_loops_and_preserves_caffeine(self):
        body = '[start]→[text = "a"]→[while(text < "b")]─[true]→[chirp(text)]→[text = "b"]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "a\n")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before while body"):
            execute(compile_source(source.replace("[☕ = 1]", "[☕ = 0]"), experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")
        output = io.StringIO()
        self.assertEqual(execute(compile_source(
            source.replace('[☕ = 1]', '[☕ = 0]').replace('[text = "a"]', '[text = "b"]'),
            experimental_functions=True,
        ), output), 0)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_scalar_comparison_resolves_scopes_without_collecting_literal_names(self):
        diagram = _eat_map(
            "unused", '[chirp("yes")]→[return]', '[chirp("no")]→[return]',
            function=True, before='[n = toString(n)]→[local text = "42"]→[ghost = "local"]→[sharedValue = "42"]→',
        )
        diagram = diagram.replace("[eat 🪰 as unused]", '[if(n == text)]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        unused = _eat_map("unused", "[return]", "[return]", function=True)
        unused = unused.replace("[eat 🪰 as unused]", '[if("web ghost" == web sharedValue)]')
        unused = unused.replace("[input]", "[true]").replace("[done]", "[false]")
        source = (
            "[☕ = 0]\nfunction f(n)\n" + diagram
            + "function unused()\n" + unused
            + '[start]→[f(42)]→[chirp(sharedValue)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"text", "ghost"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "yes\n42\n")
        self.assertEqual(program.functions[0].execution_map.automatic_local_names, {"ghost"})
        explicit = diagram.replace('[if(n == text)]', '[if(n == web text)]')
        source = "[☕ = 0]\nfunction f(n)\n" + explicit + '[start]→[text = "coffee"]→[f(42)]→[end]'
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "no\n")

    def test_experimental_scalar_comparison_validates_literals_and_keeps_normal_mode(self):
        for condition in (
            r'"bad\q" == "a"', r'"a" == "bad\q"',
            '"a" + + "b" == "ab"',
            '"a" == "a" ==', '"a" ==', '("a") == "a"',
        ):
            with self.subTest(condition=condition):
                diagram = _eat_map("unused", "[end]", "[end]")
                diagram = diagram.replace("[eat 🪰 as unused]", f"[if({condition})]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                with self.assertRaises(CompileError):
                    compile_source("[☕ = 0]\n" + diagram, experimental_functions=True)
        diagram = _eat_map("unused", "[end]", "[end]")
        diagram = diagram.replace("[eat 🪰 as unused]", '[if("a" == "a")]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaisesRegex(CompileError, "unsupported if condition"):
            compile_source("[☕ = 0]\n" + diagram)

    def test_experimental_scalar_comparison_uses_full_input_not_display_truncation(self):
        diagram = _eat_map(
            "unused", '[chirp("same")]→[end]', '[chirp("different")]→[end]',
            before='[read()]→[shown = toString(food)]→[count = length(food)]→[chirp(count)]→',
        )
        diagram = diagram.replace("[eat 🪰 as unused]", "[if(food == shown)]")
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        source = "[☕ = 0]\nfunction read()\n" + _eat_map(
            "web food", "[return]", "[return]", function=True,
        ) + diagram
        program = compile_source(source, experimental_functions=True)
        for size in (9999, 10000, 10001):
            with self.subTest(size=size):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO("あ" * size + "\n"))
                expected = "same" if size <= 10000 else "different"
                self.assertEqual(output.getvalue(), f"{size}\n{expected}\n")

    def test_experimental_scalar_comparison_example_handles_input_and_cli_step(self):
        path = ROOT / "examples" / "input_compare.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "coffee ready\n"),
            ("first coffee\n", "coffee ready\n"), ("first fly", "coffee ready\n"),
            ("First fly\n", "not coffee\n"), ("other fly\n", "not coffee\n"),
            ("\n", "not coffee\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('if(text == "first coffee")', result.stdout)
                else:
                    self.assertEqual(result.stdout, "coffee ready\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "coffee ready\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("text=first coffee", result.stderr)
        self.assertIn("food=first fly", result.stderr)
        result = subprocess.run(
            [sys.executable, str(CLI), "check", str(path)], text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("unsupported if condition", result.stderr)

    def test_experimental_replace_handles_all_matches_without_rescanning_replacements(self):
        for arguments, expected in (
            ('"coffee coffee", "coffee", "tea"', "tea tea"),
            ('"aaa", "aa", "b"', "ba"), ('"aaaa", "aa", "b"', "bb"),
            ('"a", "a", "aa"', "aa"), ('"a", "a", "a"', "a"),
            ('"aba", "a", ""', "b"), ('"", "a", "b"', ""),
            ('"coffee", "tea", "water"', "coffee"),
            ('"Coffee", "coffee", "tea"', "Coffee"),
            ('"a,b" + ",c", "," + "", "+" + ""', "a+b+c"),
            ('"a.b", ".", "!"', "a!b"), ('"aa", "a", "$1"', "$1$1"),
            (r'"a\\b", "\\", "\""', 'a"b'),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[replace("discarded", "a", "b")]→[text = replace({arguments})]→[chirp(text)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\n")

    def test_experimental_normalize_nfc_uses_unicode_18_and_preserves_input(self):
        source = (ROOT / "examples" / "normalize_nfc.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "é\n2\n1\nÅ\n가\nÀ\u0315\nﬃ\n")

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[value = normalizeNFC("a", "b")]→[end]',
                experimental_functions=True,
            )
        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[value = normalizeNFC("a")]→[end]',
                experimental_functions=False,
            )

        output = io.StringIO()
        with self.assertRaises(RuntimeError_) as error:
            execute(
                compile_source(
                    "[☕ = 0]\n[start]→[value = normalizeNFC(42)]→[chirp(value)]→[end]",
                    experimental_functions=True,
                ),
                output,
            )
        self.assertIn("normalizeNFC requires a string", str(error.exception))
        self.assertEqual(output.getvalue(), "")

    def test_experimental_case_mapping_uses_full_default_unicode_mappings(self):
        source = (ROOT / "examples" / "case_mapping.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "STRASSE\nος\ni\u0307\nFFI\nI\nE\u0301\nstraße\n",
        )

    def test_experimental_case_mapping_validates_types_arity_and_mode(self):
        for expression, message in (
            ("toUpper(42)", "toUpper requires a string"),
            ("toLower(true)", "toLower requires a string"),
        ):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[value = {expression}]→[chirp(value)]→[end]'
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "")
        for expression in ('toUpper()', 'toLower("a", "b")'):
            with self.subTest(expression=expression):
                with self.assertRaises(CompileError):
                    compile_source(
                        f'[☕ = 0]\n[start]→[value = {expression}]→[end]',
                        experimental_functions=True,
                    )
        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[value = toUpper("a")]→[end]',
                experimental_functions=False,
            )

    def test_experimental_replace_uses_exact_codepoints_without_normalization(self):
        for arguments, expected in (
            (r'"\u{3042}\u{3044}\u{3042}", "\u{3042}", "\u{1F577}"', "🕷い🕷"),
            (r'"e\u{301}", "\u{301}", "X"', "eX"),
            (r'"e\u{301}", "\u{E9}", "X"', "e\u0301"),
            (r'"\u{1F577}\u{FE0F}", "\u{FE0F}", ""', "🕷"),
        ):
            with self.subTest(arguments=arguments):
                output = io.StringIO()
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[text = replace({arguments})]→[chirp(text)]→[end]",
                    experimental_functions=True,
                ), output)
                self.assertEqual(output.getvalue(), expected + "\n")

    def test_experimental_replace_rejects_wrong_types_and_empty_old_before_assignment(self):
        for arguments, message in (
            ('42, "a", "b"', "requires three strings"), ('true, "a", "b"', "requires three strings"),
            ('"abc", 42, "b"', "requires three strings"), ('"abc", false, "b"', "requires three strings"),
            ('"abc", "a", 42', "requires three strings"), ('"abc", "a", true', "requires three strings"),
            ('"abc", "", "b"', "old must not be empty"), ('"", "", ""', "old must not be empty"),
            ('"abc", "", missing', "old must not be empty"),
            ('42, missing, missing', "requires three strings"),
            ('"abc", missing, "b"', "undefined variable: missing"),
            ('"abc", "a", missing', "undefined variable: missing"),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[local text = "unchanged"]→[text = replace({arguments})]→[chirp("not reached")]→[end]'
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[text = replace({arguments})]") + 1)
                self.assertIn('[raw] "text"=[raw] "unchanged"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())
        with self.assertRaisesRegex(RuntimeError_, "old must not be empty"):
            execute(compile_source('[☕ = 0]\n[start]→[replace("a", "", "b")]→[end]', experimental_functions=True), io.StringIO())

    def test_experimental_replace_preserves_scopes_and_shared_self_reference(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[temp = replace("web temp " + web text, web old, web replacement)]→[chirp(temp)]→'
            '[local text = "local fly"]→[text = replace(text, "fly", "coffee")]→[chirp(text)]→'
            '[web text = replace(text, web old, web replacement)]→[n = toString(n)]→[n = replace(n, "4", "5")]→'
            '[chirp(n)]→[return]\n'
            '[start]→[text = "first fly"]→[old = "fly"]→[replacement = "coffee"]→[f(42)]→[chirp(text)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "text"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "web temp first coffee\nlocal coffee\n52\nfirst coffee\n")
        for expression in ('replace("abc", web temp, "x")', 'replace("abc", "a", web temp)'):
            with self.subTest(expression=expression):
                source = (
                    f"[☕ = 0]\nfunction unused()\n[function start]→[{expression}]→[return]\n"
                    'function f()\n[function start]→[temp = "a"]→[return]\n'
                    "[start]→[f()]→[chirp(temp)]→[end]"
                )
                program = compile_source(source, experimental_functions=True)
                self.assertNotIn("temp", program.functions[1].execution_map.local_names)
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), "a\n")

    def test_experimental_replace_preserves_expanded_results_and_original_input(self):
        for original, expected in (
            ("x" + "あ" * 4999, "x" + "🕷️" * 4999),
            ("あ" * 5000, "🕷️" * 5000), ("あ" * 5001, "🕷️" * 5001),
        ):
            with self.subTest(result_length=len(expected)):
                source = "[☕ = 0]\n" + _eat_map(
                    "food", r'[text = replace(food, "\u{3042}", "\u{1F577}\u{FE0F}")]→'
                    "[shown = toString(text)]→[chirp(text)]→[chirp(shown)]→[chirp(food)]→[end]", "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(original + "\n"))
                shown = expected if len(expected) <= 10000 else expected[:9999] + "…"
                self.assertEqual(output.getvalue(), f"{expected}\n{shown}\n{original}\n")

    def test_experimental_replace_returns_text_and_supports_explicit_numeric_conversion(self):
        source = (
            '[☕ = 0]\n[start]→[text = replace("4,2", ",", "")]→[number = toNumber(text)]→'
            "[answer = number + 1]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "43\n")
        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(compile_source(
                '[☕ = 0]\n[start]→[text = replace("4,2", ",", "")]→[answer = text + 1]→[end]',
                experimental_functions=True,
            ), io.StringIO())

    def test_experimental_replace_validates_arity_escapes_and_gates_reserved_names(self):
        for arguments in ("", '"a"', '"a", "b"', '"a", "b", "c", "d"', '"a", "b",', r'"\q", "a", "b"', r'"a", "\q", "b"', r'"a", "a", "\q"', 'trim("a"), "a", "b"'):
            with self.subTest(arguments=arguments), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[replace({arguments})]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[replace = 7]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\nfunction replace(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[text = replace("a", "a", "b")]→[end]')
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[replace = 7]→[chirp(replace)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_replace_example_preserves_input_and_works_with_cli_step(self):
        path = ROOT / "examples" / "input_replace.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "first coffee\nfirst fly\n"),
            ("flyfly\n", "coffeecoffee\nflyfly\n"), ("FLY\n", "FLY\nFLY\n"),
            ("🕷️ fly\n", "🕷️ coffee\n🕷️ fly\n"), ("\n", "\n\n"),
            ("fly", "coffee\nfly\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('replace(food, "fly", "coffee")', result.stdout)
                else:
                    self.assertEqual(result.stdout, "first coffee\nfirst fly\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "first coffee\nfirst fly\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("text=first coffee", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_substring_includes_start_excludes_end_and_clamps_large_indices(self):
        for arguments, expected in (
            ('"coffee", 1, 4', "off"), ('"coffee", 0, 6', "coffee"),
            ('"coffee", 2, 2', ""), ('"coffee", 4, 2', ""),
            ('"coffee", 3, 99', "fee"), ('"coffee", 99, 100', ""),
            ('"", 0, 0', ""), ('"", 0, 99', ""),
            ('"a,b" + ",c", 1 + 0, 3 + 1', ",b,"),
            ('"abc", 0, 9999999999999999999999999999999999', "abc"),
            ('"abc", 9999999999999999999999999999999999, 9999999999999999999999999999999999', ""),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[substring("discarded", 0, 1)]→[text = substring({arguments})]→[chirp(text)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\n")

        source = (
            '[☕ = 0]\n[start]→[text = "coffee:fly"]→[begin = findText(text, ":")]→[begin = begin + 1]→'
            "[finish = length(text)]→[part = substring(text, begin, finish)]→[chirp(part)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "fly\n")

    def test_experimental_substring_uses_codepoint_boundaries_and_keeps_combining_characters(self):
        for begin, finish, expected in (
            (0, 1, "あ"), (1, 2, "🕷"), (2, 3, "\uFE0F"), (3, 5, "e\u0301"),
            (4, 5, "\u0301"), (0, 99, "あ🕷️e\u0301"),
        ):
            with self.subTest(begin=begin, finish=finish):
                source = (
                    '[☕ = 0]\n[start]→[original = "\\u{3042}\\u{1F577}\\u{FE0F}e\\u{301}"]→'
                    f'[text = substring(original, {begin}, {finish})]→[chirp(text)]→[chirp(original)]→[end]'
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\nあ🕷️e\u0301\n")

    def test_experimental_substring_rejects_wrong_types_and_negative_indices_before_assignment(self):
        for arguments, message in (
            ('42, 0, 1', "substring requires a string"),
            ('true, 0, 1', "substring requires a string"),
            ('"abc", true, 1', "substring start requires an integer"),
            ('"abc", 0, false', "substring end requires an integer"),
            ('"abc", "0", 1', "substring start requires an integer"),
            ('"abc", 0, "1"', "substring end requires an integer"),
            ('"abc", negative, 1', "substring start must be nonnegative"),
            ('"abc", 0, negative', "substring end must be nonnegative"),
            ('42, missing, missing', "substring requires a string"),
            ('"abc", negative, missing', "substring start must be nonnegative"),
            ('"abc", 0, missing', "undefined variable: missing"),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[negative = toNumber("-1")]→[local text = "unchanged"]→[text = substring({arguments})]→[chirp("not reached")]→[end]'
                output, observation = io.StringIO(), io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[text = substring({arguments})]") + 1)
                self.assertIn('[raw] "text"=[raw] "unchanged"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_substring_preserves_scope_and_resolves_all_three_arguments(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[local begin = 1]→[temp = substring("web temp " + web text, begin, n)]→[chirp(temp)]→'
            '[local text = "local"]→[text = substring(text, begin, 4)]→[chirp(text)]→'
            '[web text = substring(text, web begin, web finish)]→[return]\n'
            '[start]→[text = "coffee"]→[begin = 4]→[finish = 6]→[f(12)]→[chirp(text)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"begin", "temp", "text"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "eb temp cof\noca\nee\n")
        for expression in ('substring("abc", web temp, 3)', 'substring("abc", 0, web temp)'):
            with self.subTest(expression=expression):
                source = (
                    f"[☕ = 0]\nfunction unused()\n[function start]→[{expression}]→[return]\n"
                    "function f()\n[function start]→[temp = 2]→[return]\n"
                    "[start]→[f()]→[chirp(temp)]→[end]"
                )
                program = compile_source(source, experimental_functions=True)
                self.assertNotIn("temp", program.functions[1].execution_map.local_names)
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), "2\n")

    def test_experimental_substring_preserves_long_results_and_original_input(self):
        for length in (9999, 10000, 10001):
            with self.subTest(length=length):
                selected = "あ" * (length - 1) + "🕷"
                original = "x" + selected + "y"
                source = "[☕ = 0]\n" + _eat_map(
                    "food", f"[text = substring(food, 1, {length + 1})]→[shown = toString(text)]→"
                    "[chirp(text)]→[chirp(shown)]→[chirp(food)]→[end]", "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(original + "\n"))
                expected_shown = selected if length <= 10000 else selected[:9999] + "…"
                self.assertEqual(output.getvalue(), f"{selected}\n{expected_shown}\n{original}\n")

    def test_experimental_substring_results_remain_strings_not_numbers_or_booleans(self):
        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(compile_source(
                '[☕ = 0]\n[start]→[text = substring("42", 0, 2)]→[answer = text + 1]→[end]',
                experimental_functions=True,
            ), io.StringIO())
        diagram = _eat_map("unused", "[end]", "[end]", before='[text = substring("a", 0, 0)]')
        diagram = diagram.replace("[eat 🪰 as unused]", "[if(text)]")
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())
        source = (
            '[☕ = 0]\nfunction f(n) returns\n[function start]→[text = substring("42", 0, 2)]→[return text]\n'
            "[start]→[answer = f(1)]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "42\n")

    def test_experimental_substring_validates_arity_escapes_and_gates_reserved_names(self):
        for arguments in ("", '"a"', '"a", 0', '"a", 0, 1, 2', '"a", 0,', r'"\q", 0, 1', 'trim("a"), 0, 1'):
            with self.subTest(arguments=arguments), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[substring({arguments})]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[substring = 7]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\nfunction substring(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[text = substring("a", 0, 1)]→[end]')
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[substring = 7]→[chirp(substring)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")
        diagram = _eat_map("unused", "[end]", "[end]")
        diagram = diagram.replace("[eat 🪰 as unused]", '[if(substring("a", 0, 1))]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n" + diagram, experimental_functions=True)

    def test_experimental_substring_example_handles_input_eof_and_cli_step(self):
        path = ROOT / "examples" / "input_substring.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "first\nfly\n"),
            ("🕷️coffee\n", "🕷️cof\nee\n"), ("fly\n", "fly\n\n"),
            ("\n", "\n\n"), ("fly", "fly\n\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn("substring(food, 0, 5)", result.stdout)
                    self.assertIn("substring(food, 6, 9)", result.stdout)
                else:
                    self.assertEqual(result.stdout, "first\nfly\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "first\nfly\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("first=first", result.stderr)
        self.assertIn("last=fly", result.stderr)

    def test_experimental_text_find_returns_first_last_missing_and_empty_indices(self):
        for name, repeated, empty, comma in (
            ("findText", 0, 5, 1), ("findTextLast", 2, 5, 3),
        ):
            for arguments, expected in (
                ('"ababa", "aba"', repeated), ('"ababa", "z"', -1),
                ('"", "a"', -1), ('"", ""', 0),
                ('"ababa", ""', 0 if name == "findText" else empty),
                ('"Coffee", "coffee"', -1), ('"a,b" + ",c", ","', comma),
                ('"a", "longer"', -1),
            ):
                with self.subTest(name=name, arguments=arguments):
                    source = f'[☕ = 0]\n[start]→[{name}("discarded", "")]→[index = {name}({arguments})]→[chirp(index)]→[end]'
                    output = io.StringIO()
                    execute(compile_source(source, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), f"{expected}\n")

    def test_experimental_text_find_uses_codepoint_indices_without_normalization(self):
        for name, japanese in (("findText", 0), ("findTextLast", 5)):
            for part, expected in (
                (r"\u{3042}", japanese), (r"\u{1F577}", 1),
                (r"\u{FE0F}", 2), (r"\u{301}", 4), (r"\u{E9}", -1),
            ):
                with self.subTest(name=name, part=part):
                    source = (
                        '[☕ = 0]\n[start]→[text = "\\u{3042}\\u{1F577}\\u{FE0F}e\\u{301}\\u{3042}"]→'
                        f'[index = {name}(text, "{part}")]→[chirp(index)]→[chirp(text)]→[end]'
                    )
                    output = io.StringIO()
                    execute(compile_source(source, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), f"{expected}\nあ🕷️e\u0301あ\n")

    def test_experimental_text_find_negative_results_work_as_numbers_and_need_explicit_conditions(self):
        for name in ("findText", "findTextLast"):
            with self.subTest(name=name):
                source = (
                    f'[☕ = 0]\nfunction search(n) returns\n[function start]→[index = {name}("a", "z")]→[return index]\n'
                    "function increment(n) returns\n[function start]→[return n + 1]\n"
                    "[start]→[index = search(42)]→[chirp(index)]→[next = increment(index)]→[chirp(next)]→"
                    "[number = toNumber(index)]→[chirp(number)]→[text = toString(index)]→[chirp(text)]→[end]"
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "-1\n0\n-1\n-1\n")
                for part, expected in (("a", "found\n"), ("z", "missing\n")):
                    diagram = _eat_map(
                        "unused", '[chirp("found")]→[end]', '[chirp("missing")]→[end]',
                        before=f'[index = {name}("a", "{part}")]',
                    )
                    diagram = diagram.replace("[eat 🪰 as unused]", "[if(index >= 0)]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    output = io.StringIO()
                    execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), expected)
                    with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
                        execute(compile_source(
                            "[☕ = 0]\n" + diagram.replace("[if(index >= 0)]", "[if(index)]"),
                            experimental_functions=True,
                        ), io.StringIO())

    def test_experimental_text_find_rejects_wrong_types_before_assignment(self):
        for name in ("findText", "findTextLast"):
            for arguments, message in (
                ('42, "a"', "requires two strings"), ('"a", false', "requires two strings"),
                ('missing, "a"', "undefined variable: missing"),
                ('"a", missing', "undefined variable: missing"),
                ("42, missing", "requires two strings"),
            ):
                with self.subTest(name=name, arguments=arguments):
                    source = f'[☕ = 0]\n[start]→[local index = 99]→[index = {name}({arguments})]→[chirp("not reached")]→[end]'
                    output, observation = io.StringIO(), io.StringIO()
                    with self.assertRaisesRegex(RuntimeError_, message) as caught:
                        execute(compile_source(source, experimental_functions=True), output, observation=observation)
                    self.assertEqual(output.getvalue(), "")
                    self.assertEqual(caught.exception.diagnostic.row, 2)
                    self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[index = {name}({arguments})]") + 1)
                    self.assertIn('[raw] "index"=[raw] "99"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                    self.assertNotIn("finished", observation.getvalue())

    def test_experimental_text_find_preserves_scope_and_shared_self_reference(self):
        for name, first_index, shared_index in (("findText", 12, 3), ("findTextLast", 18, 9)):
            with self.subTest(name=name):
                source = (
                    "[☕ = 0]\nfunction f(n)\n"
                    f'[function start]→[temp = {name}("web temp " + web text, web part)]→[chirp(temp)]→'
                    f'[local part = "missing"]→[part = {name}(web text, part)]→[chirp(part)]→'
                    f'[web part = {name}(web text, part)]→[n = toString(n)]→[n = {name}(n, "4")]→[chirp(n)]→[return]\n'
                    '[start]→[text = "coffeecoffee"]→[part = "fee"]→[f(42)]→[chirp(part)]→[end]'
                )
                program = compile_source(source, experimental_functions=True)
                self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "part"})
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), f"{first_index}\n-1\n0\n{shared_index}\n")

    def test_experimental_text_find_searches_complete_input_beyond_to_string_limit(self):
        text = "head" + "あ" * 10000 + "tailtail"
        for name, expected in (("findText", 10004), ("findTextLast", 10008)):
            with self.subTest(name=name):
                source = "[☕ = 0]\n" + _eat_map(
                    "food", f'[index = {name}(food, "tail")]→[shown = toString(food)]→'
                    f'[short_index = {name}(shown, "tail")]→[chirp(index)]→[chirp(short_index)]→[chirp(food)]→[end]',
                    "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
                self.assertEqual(output.getvalue(), f"{expected}\n-1\n{text}\n")

    def test_experimental_text_find_validates_arguments_and_gates_reserved_names(self):
        for name in ("findText", "findTextLast"):
            for arguments in ("", '"a"', '"a", "b", "c"', '"a",', r'"\q", "a"', r'"a", "\q"', 'trim("a"), "a"'):
                with self.subTest(name=name, arguments=arguments), self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[{name}({arguments})]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{name} = 7]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\nfunction {name}(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f'[☕ = 0]\n[start]→[index = {name}("a", "a")]→[end]')
            diagram = _eat_map("unused", "[end]", "[end]")
            diagram = diagram.replace("[eat 🪰 as unused]", f'[if({name}("a", "a"))]')
            diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
            with self.assertRaises(CompileError):
                compile_source("[☕ = 0]\n" + diagram, experimental_functions=True)
            output = io.StringIO()
            execute(compile_source(f"[☕ = 0]\n[start]→[{name} = 7]→[chirp({name})]→[end]"), output)
            self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_text_find_example_handles_input_eof_and_cli_step(self):
        path = ROOT / "examples" / "input_find.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "6\n6\n"),
            ("fly and fly\n", "0\n8\n"), ("あ fly あ fly\n", "2\n8\n"),
            ("FLY\n", "-1\n-1\n"), ("\n", "-1\n-1\n"), ("fly", "0\n0\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('findText(food, "fly")', result.stdout)
                    self.assertIn('findTextLast(food, "fly")', result.stdout)
                else:
                    self.assertEqual(result.stdout, "6\n6\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "6\n6\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("first=6", result.stderr)
        self.assertIn("last=6", result.stderr)

    def test_experimental_text_edges_match_exact_prefixes_and_suffixes(self):
        for name, matching, nonmatching in (
            ("startsWith", "cof", "fee"), ("endsWith", "fee", "cof"),
        ):
            for arguments, expected in (
                (f'"coffee", "{matching}"', "true"),
                (f'"coffee", "{nonmatching}"', "false"),
                (f'"Coffee", "{matching.upper()}"', "false"),
                (f'" coffee ", "{matching}"', "false"),
                ('"coffee", "coffeecoffee"', "false"),
                ('"", ""', "true"), ('"coffee", ""', "true"), ('"", "a"', "false"),
                ('"a,b" + ",a,b", "a," + "b"', "true"),
                (r'"e\u{301}", "\u{E9}"', "false"),
                (r'"\u{1F577}\u{FE0F}", "\u{1F577}\u{FE0F}"', "true"),
                (r'"\u{1F577}\u{FE0F}", "\u{1F577}"', "true" if name == "startsWith" else "false"),
            ):
                with self.subTest(name=name, arguments=arguments):
                    source = f'[☕ = 0]\n[start]→[{name}("discarded", "")]→[found = {name}({arguments})]→[chirp(found)]→[end]'
                    output = io.StringIO()
                    execute(compile_source(source, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), expected + "\n")

    def test_experimental_text_edges_reject_wrong_types_before_assignment(self):
        for name in ("startsWith", "endsWith"):
            for arguments, message in (
                ('42, "a"', "requires two strings"), ('"a", false', "requires two strings"),
                ('missing, "a"', "undefined variable: missing"),
                ('"a", missing', "undefined variable: missing"),
                ("42, missing", "requires two strings"),
            ):
                with self.subTest(name=name, arguments=arguments):
                    source = f'[☕ = 0]\n[start]→[local found = false]→[found = {name}({arguments})]→[chirp("not reached")]→[end]'
                    output, observation = io.StringIO(), io.StringIO()
                    with self.assertRaisesRegex(RuntimeError_, message) as caught:
                        execute(compile_source(source, experimental_functions=True), output, observation=observation)
                    self.assertEqual(output.getvalue(), "")
                    self.assertEqual(caught.exception.diagnostic.row, 2)
                    self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[found = {name}({arguments})]") + 1)
                    self.assertIn('[raw] "found"=[raw] "false"', observation.getvalue().rsplit("[SpiderCam step=", 1)[1])
                    self.assertNotIn("finished", observation.getvalue())

    def test_experimental_text_edges_direct_conditions_and_loops_recheck_changed_text(self):
        for name in ("startsWith", "endsWith"):
            for kind in ("if", "while"):
                for part, matched in (("x", True), ("z", False)):
                    with self.subTest(name=name, kind=kind, part=part):
                        diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                        diagram = diagram.replace("[eat 🪰 as unused]", f'[{kind}({name}("x", "{part}"))]')
                        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                        output = io.StringIO()
                        remaining = execute(compile_source("[☕ = 1]\n" + diagram, experimental_functions=True), output)
                        self.assertEqual(output.getvalue(), "yes\n" if matched else "no\n")
                        self.assertEqual(remaining, 0 if kind == "while" and matched else 1)
                        if kind == "while" and matched:
                            with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted"):
                                execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())
            body = f'[start]→[text = "x"]→[while({name}(text, "x"))]─[true]→[chirp("tick")]→[text = ""]┘'
            left, right = body.index("[while"), len(body) - 1
            source = (
                "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
                + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
                + " " * left + "│\n" + " " * left + "[false]\n"
                + " " * left + "↓\n" + " " * left + "[end]"
            )
            output = io.StringIO()
            self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
            self.assertEqual(output.getvalue(), "tick\n")

    def test_experimental_text_edges_preserve_scopes_and_shared_self_reference(self):
        for name, part, parameter_result in (("startsWith", "co", "true"), ("endsWith", "ee", "false")):
            with self.subTest(name=name):
                source = (
                    "[☕ = 0]\nfunction f(n)\n"
                    f'[function start]→[discarded = {name}("web temp ", "web")]→[temp = {name}(web text, web part)]→'
                    f'[chirp(temp)]→[local part = "missing"]→[part = {name}(web text, part)]→[chirp(part)]→'
                    f'[web part = {name}(web text, part)]→[n = toString(n)]→[n = {name}(n, "4")]→[chirp(n)]→[return]\n'
                    f'[start]→[text = "coffee"]→[part = "{part}"]→[f(42)]→[chirp(part)]→[end]'
                )
                program = compile_source(source, experimental_functions=True)
                self.assertEqual(program.functions[0].execution_map.local_names, {"discarded", "temp", "part"})
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), f"true\nfalse\n{parameter_result}\ntrue\n")

    def test_experimental_text_edges_use_complete_input_and_do_not_modify_it(self):
        text = "head" + "あ" * 10000 + "tail"
        for name, part, shortened in (("startsWith", "head", "true"), ("endsWith", "tail", "false")):
            with self.subTest(name=name):
                source = "[☕ = 0]\n" + _eat_map(
                    "food", f'[found = {name}(food, "{part}")]→[shown = toString(food)]→'
                    f'[short_found = {name}(shown, "{part}")]→[chirp(found)]→[chirp(short_found)]→[chirp(food)]→[end]',
                    "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
                self.assertEqual(output.getvalue(), f"true\n{shortened}\n{text}\n")

    def test_experimental_text_edges_validate_arguments_and_gate_reserved_names(self):
        for name in ("startsWith", "endsWith"):
            for arguments in ("", '"a"', '"a", "b", "c"', '"a",', r'"\q", "a"', r'"a", "\q"', 'trim("a"), "a"'):
                with self.subTest(name=name, arguments=arguments), self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→[{name}({arguments})]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{name} = 7]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\nfunction {name}(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
            with self.assertRaises(CompileError):
                compile_source(f'[☕ = 0]\n[start]→[found = {name}("a", "a")]→[end]')
            output = io.StringIO()
            execute(compile_source(f"[☕ = 0]\n[start]→[{name} = 7]→[chirp({name})]→[end]"), output)
            self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_text_edges_example_works_with_cli_check_map_run_and_step(self):
        path = ROOT / "examples" / "text_edges.dso"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions"],
                    text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('startsWith(filename, "coffee")', result.stdout)
                    self.assertIn('endsWith(filename, ".dso")', result.stdout)
                else:
                    self.assertEqual(result.stdout, "true\ntrue\nfalse\nfalse\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "true\ntrue\nfalse\nfalse\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("filename=iced.txt", result.stderr)
        self.assertIn("suffix=false", result.stderr)

    def test_experimental_contains_text_returns_boolean_and_handles_literal_commas_and_empty_needle(self):
        for arguments, expected in (
            ('"coffee", "fee"', "true"), ('"coffee", "tea"', "false"),
            ('"Coffee", "coffee"', "false"), ('"", ""', "true"),
            ('"coffee", ""', "true"), ('"", "a"', "false"),
            ('"a,b" + ",c", "," + "c"', "true"),
            (r'"quote\", end", "\", "', "true"),
            (r'"e\u{301}", "\u{301}"', "true"),
            (r'"e\u{301}", "\u{E9}"', "false"),
            (r'"\u{1F577}\u{FE0F}", "\u{1F577}"', "true"),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[containsText("discarded", "")]→[found = containsText({arguments})]→[chirp(found)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\n")

    def test_experimental_contains_text_preserves_single_argument_builtin_parsing(self):
        for name, literal, expected in (
            ("toString", '"a,b"', "a,b"), ("trim", '" a,b "', "a,b"),
            ("length", '"a,b"', "3"), ("canConvertToNumber", '"4,2"', "false"),
            ("toNumber", '"42"', "42"),
        ):
            with self.subTest(name=name):
                source = f"[☕ = 0]\n[start]→[answer = {name}({literal})]→[chirp(answer)]→[end]"
                program = compile_source(source, experimental_functions=True)
                self.assertEqual(program.execution_map.instructions[1].arguments, (literal,))
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), expected + "\n")
                with self.assertRaisesRegex(CompileError, "exactly one supported argument"):
                    compile_source(f'[☕ = 0]\n[start]→[{name}("a", "b")]→[end]', experimental_functions=True)

    def test_experimental_contains_text_rejects_non_strings_and_evaluates_arguments_left_to_right(self):
        for arguments, message in (
            ('42, "a"', "requires two strings"), ('"42", 42', "requires two strings"),
            ('true, "a"', "requires two strings"), ('"a", false', "requires two strings"),
            ('missing, "a"', "undefined variable: missing"),
            ('"a", missing', "undefined variable: missing"),
            ("42, missing", "requires two strings"),
        ):
            with self.subTest(arguments=arguments):
                source = f'[☕ = 0]\n[start]→[local found = false]→[found = containsText({arguments})]→[chirp("not reached")]→[end]'
                output = io.StringIO()
                observation = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[found = containsText({arguments})]") + 1)
                final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
                self.assertIn('[raw] "found"=[raw] "false"', final_frame)
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_contains_text_direct_conditions_preserve_while_caffeine_rules(self):
        for kind in ("if", "while"):
            for arguments, matched in (('"a,b", ","', True), ('"a,b", "z"', False)):
                with self.subTest(kind=kind, arguments=arguments):
                    diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                    diagram = diagram.replace("[eat 🪰 as unused]", f"[{kind}(containsText({arguments}))]")
                    diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                    output = io.StringIO()
                    remaining = execute(compile_source("[☕ = 1]\n" + diagram, experimental_functions=True), output)
                    self.assertEqual(output.getvalue(), "yes\n" if matched else "no\n")
                    self.assertEqual(remaining, 0 if kind == "while" and matched else 1)
                    if kind == "while" and matched:
                        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted"):
                            execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())
        diagram = _eat_map("unused", "[end]", "[end]")
        diagram = diagram.replace("[eat 🪰 as unused]", '[if(containsText("a", 42))]')
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaisesRegex(RuntimeError_, "requires two strings"):
            execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())
        body = '[start]→[text = "x"]→[while(containsText(text, "x"))]─[true]→[chirp("tick")]→[text = ""]┘'
        left, right = body.index("[while"), len(body) - 1
        source = (
            "[☕ = 1]\n" + " " * left + "┌" + "─" * (right - left - 1) + "┐\n"
            + " " * left + "↓" + " " * (right - left - 1) + "│\n" + body + "\n"
            + " " * left + "│\n" + " " * left + "[false]\n"
            + " " * left + "↓\n" + " " * left + "[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "tick\n")

    def test_experimental_contains_text_preserves_scope_and_shared_self_reference_in_both_arguments(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[n = toString(n)]→[n = containsText(n, "2")]→[chirp(n)]→'
            '[temp = containsText("web temp " + web text, web needle)]→[chirp(temp)]→'
            '[local needle = "other"]→[needle = containsText(web text, needle)]→[chirp(needle)]→'
            '[web needle = containsText(web text, needle)]→[return]\n'
            '[start]→[text = "coffee"]→[needle = "fee"]→[f(42)]→[chirp(needle)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "needle"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "true\ntrue\nfalse\ntrue\n")
        source = (
            '[☕ = 0]\nfunction unused()\n[function start]→[containsText("prefix", web temp)]→[return]\n'
            'function f()\n[function start]→[temp = "fix"]→[return]\n'
            '[start]→[f()]→[found = containsText("prefix", temp)]→[chirp(found)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertNotIn("temp", program.functions[1].execution_map.local_names)
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "true\n")

    def test_experimental_contains_text_searches_complete_input_without_to_string_truncation(self):
        text = "あ" * 10000 + "needle"
        source = "[☕ = 0]\n" + _eat_map(
            "food", '[found = containsText(food, "needle")]→[shown = toString(food)]→'
            '[short_found = containsText(shown, "needle")]→[count = length(food)]→'
            "[chirp(found)]→[chirp(short_found)]→[chirp(count)]→[chirp(food)]→[end]", "[end]",
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
        self.assertEqual(output.getvalue(), f"true\nfalse\n10006\n{text}\n")

    def test_experimental_contains_text_validates_arity_escapes_and_reserved_names(self):
        for box in (
            "containsText()", 'containsText("a")', 'containsText("a", "b", "c")',
            'containsText("a",)', r'containsText("\q", "a")', r'containsText("a", "\q")',
            'containsText(trim("a"), "a")', "containsText = 7",
        ):
            with self.subTest(box=box), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{box}]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\nfunction containsText(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[found = containsText("a", "a")]→[end]')
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[containsText = 7]→[chirp(containsText)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_contains_text_example_handles_input_eof_and_cli_step(self):
        path = ROOT / "examples" / "input_contains.dso"
        input_path = ROOT / "examples" / "input_food.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "fly found\n"),
            ("butterfly\n", "fly found\n"), ("FLY\n", "no fly\n"),
            ("\n", "no fly\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn('containsText(food, "fly")', result.stdout)
                else:
                    self.assertEqual(result.stdout, "fly found\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "fly found\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("food=first fly", result.stderr)

    def test_experimental_split_join_and_string_list_length(self):
        source = (
            '[☕ = 0]\n[start]→[items = split("a,,b,", ",")]→[chirp(items)]→'
            '[joined = join(items, "|")]→[chirp(joined)]→[chirp(length(items))]→'
            '[shown = toString(items)]→[chirp(shown)]→[characters = split("蜘蛛", "")]→'
            '[chirp(join(characters, "-"))]→[empty = split("", "")]→[chirp(empty)]→'
            '[empty = split("", ",")]→[chirp(empty)]→[chirp(join(empty, ","))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '["a", "", "b", ""]\na||b|\n4\n["a", "", "b", ""]\n蜘-蛛\n[]\n[""]\n\n',
        )

    def test_experimental_list_literals_support_nested_value_expressions(self):
        source = (ROOT / "examples" / "list_literals.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '[]\n[3, "coffee", true, [[2, 3], []], 2, 2, 1]\n'
            '[2, 3]\ntrue\n[2, 3]\n3\n[6, 7]\n',
        )

        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[items = []]→[end]')

        for expression in ("[, 1]", "[1,]", "[1,,2]"):
            with self.subTest(expression=expression), self.assertRaises(CompileError):
                compile_source(
                    f'[☕ = 0]\n[start]→[items = {expression}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_slices_support_strings_lists_and_ordered_endpoints(self):
        source = (ROOT / "examples" / "slices.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '[1, 2, 3]\n[0, 1]\n[4, 5]\n[0, 1, 2, 3, 4, 5]\n'
            '[]\n[]\n蜘蛛\n[[\"shared\", \"inside\"], \"tail\"]\n'
            '[[\"shared\", \"inside\"], \"tail\", \"outside\"]\n[3]\n3\n',
        )

        with self.assertRaises(CompileError):
            compile_source(source)
        for expression in ("items[::]", "items[:1:2]"):
            with self.subTest(expression=expression), self.assertRaises(CompileError):
                compile_source(
                    f'[☕ = 0]\n[start]→[items = [1, 2]]→[value = {expression}]→[end]',
                    experimental_functions=True,
                )
        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = [1, 2]]→[items[0:1] = [3]]→[end]',
                experimental_functions=True,
            )

    def test_experimental_slices_reject_invalid_types_and_negative_endpoints(self):
        for expression, message in (
            ('1[:]', "slicing requires a string or list"),
            ('"text"[true:]', "slice start requires an integer"),
            ('"text"[:toNumber("-1")]', "slice end must be nonnegative"),
            ('[1, 2][false:]', "slice start requires an integer"),
        ):
            source = f'[☕ = 0]\n[start]→[chirp({expression})]→[end]'
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(
                        compile_source(source, experimental_functions=True),
                        io.StringIO(),
                    )

    def test_experimental_string_indexing_returns_unicode_codepoints(self):
        source = (ROOT / "examples" / "string_indexing.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "a\n蜘\n蛛\nz\n猫\n")

        with self.assertRaises(CompileError):
            compile_source(source)
        for expression, message in (
            ('"text"[true]', "string index requires an integer"),
            ('"text"[toNumber("-1")]', "string index out of range"),
            ('"text"[4]', "string index out of range"),
            ("1[0]", "indexing requires a string or list"),
        ):
            program_source = f'[☕ = 0]\n[start]→[chirp({expression})]→[end]'
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(
                        compile_source(program_source, experimental_functions=True),
                        io.StringIO(),
                    )

        assignment = (
            '[☕ = 0]\n[start]→[text = "text"]→[text[0] = "T"]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "indexed assignment requires a list"):
            execute(compile_source(assignment, experimental_functions=True), io.StringIO())

    def test_experimental_shared_lists_indexing_push_and_shallow_copy(self):
        source = (ROOT / "examples" / "shared_lists.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            'inserted\n'
            '["first", "changed", "b", 42, "tail", "function"]\n'
            '["first", true, "b", 42, "tail", "function"]\n'
            '[-2, 3, 3, 10]\n'
            '[10, 3, 3, -2]\n'
            '["a", "b", "b", "あ"]\n'
            '["あ", "b", "b", "a"]\n'
            '[]\n'
            '0\n-1\n1\n-1\n-1\n0\n0\n'
            '[["shared"]]\n[["shared"], <cycle>]\n',
        )

    def test_experimental_find_last_searches_snapshot_with_structural_equality(self):
        source = (ROOT / "examples" / "find_last.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "2\n-1\n-1\n-1\n1\n1\n")

        invalid_list = (
            '[☕ = 0]\n[start]→[items = "not a list"]→[findLast(items, 1)]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "findLast requires a list"):
            execute(
                compile_source(invalid_list, experimental_functions=True),
                io.StringIO(),
            )

        for statement in ("findLast(items)", "findLast(items, 1, 2)"):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_contains_searches_with_structural_equality(self):
        source = (ROOT / "examples" / "contains.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\nfalse\nfalse\ntrue\nfalse\ntrue\ntrue\ntrue\n",
        )

        invalid_list = (
            '[☕ = 0]\n[start]→[items = "not a list"]→[contains(items, 1)]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "contains requires a list"):
            execute(
                compile_source(invalid_list, experimental_functions=True),
                io.StringIO(),
            )

        for statement in ("contains(items)", "contains(items, 1, 2)"):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_pop_returns_and_removes_last_value(self):
        source = (ROOT / "examples" / "pop.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            'b\n["a"]\n["n", "e", "s", "t", "e", "d"]\n["a"]\ntrue\n["a"]\n',
        )

        for statement, message in (
            ('pop("not a list")', "pop requires a list"),
            ('pop(items)', "pop requires a non-empty list"),
        ):
            with self.subTest(statement=statement):
                source = (
                    '[☕ = 0]\n[start]→[items = split("", "")]→'
                    f'[{statement}]→[end]'
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(
                        compile_source(source, experimental_functions=True),
                        io.StringIO(),
                    )

        for statement in ("pop()", "pop(items, 1)"):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_shift_returns_and_removes_first_value(self):
        source = (ROOT / "examples" / "shift.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            'a\n["b"]\nb\n[42]\n42\n[["nested"]]\n["nested"]\n[]\n',
        )

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = split("x", "")]→'
                '[shift(items)]→[end]'
            )

        for statement, message in (
            ('shift("not a list")', "shift requires a list"),
            ("shift(items)", "shift requires a non-empty list"),
        ):
            with self.subTest(statement=statement):
                source = (
                    '[☕ = 0]\n[start]→[items = split("", "")]→'
                    f'[{statement}]→[end]'
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(
                        compile_source(source, experimental_functions=True),
                        io.StringIO(),
                    )

        for statement in ("shift()", "shift(items, 1)"):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_remove_value_removes_first_structural_match(self):
        source = (ROOT / "examples" / "remove_value.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '["a", "b"]\n["a", "b", ["nested"]]\n["a", "b"]\n'
            '["a", "b"]\n["b"]\n',
        )

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = split("x", "")]→'
                '[removeValue(items, "x")]→[end]'
            )

        for statement, message in (
            ('removeValue("not a list", "x")', "removeValue requires a list"),
            ('removeValue(items, "missing")', "removeValue could not find a matching value"),
        ):
            with self.subTest(statement=statement):
                source = (
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]'
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(
                        compile_source(source, experimental_functions=True),
                        io.StringIO(),
                    )

        for statement in (
            'removeValue(items, "x", "extra")',
            "removeValue(items)",
        ):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_reverse_mutates_shared_list_in_place(self):
        source = (ROOT / "examples" / "reverse.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '["c", "b", "a"]\n[["nested"], "a", "b", "c"]\n[]\n',
        )

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = split("x", "")]→'
                '[reverse(items)]→[end]'
            )

        with self.assertRaisesRegex(RuntimeError_, "reverse requires a list"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[reverse("not a list")]→[end]',
                    experimental_functions=True,
                ),
                io.StringIO(),
            )

        for statement in ("reverse()", 'reverse(items, "extra")'):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_clear_empties_shared_list_in_place(self):
        source = (ROOT / "examples" / "clear.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '[]\n[["nested"]]\n[]\n[]\n',
        )

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = split("x", "")]→'
                '[clear(items)]→[end]'
            )

        with self.assertRaisesRegex(RuntimeError_, "clear requires a list"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[clear("not a list")]→[end]',
                    experimental_functions=True,
                ),
                io.StringIO(),
            )

        for statement in ("clear()", 'clear(items, "extra")'):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

    def test_experimental_unshift_adds_values_to_shared_list_front(self):
        source = (ROOT / "examples" / "unshift.dso").read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            '["front", "a", "b"]\n[42, "front", "a", "b"]\n[true]\n'
            '[["nested"], 42, "front", "a", "b"]\n',
        )

        with self.assertRaises(CompileError):
            compile_source(
                '[☕ = 0]\n[start]→[items = split("x", "")]→'
                '[unshift(items, 1)]→[end]'
            )

        with self.assertRaisesRegex(RuntimeError_, "unshift requires a list"):
            execute(
                compile_source(
                    '[☕ = 0]\n[start]→[unshift("not a list", 1)]→[end]',
                    experimental_functions=True,
                ),
                io.StringIO(),
            )

        for statement in ("unshift(items)", "unshift(items, 1, 2)"):
            with self.subTest(statement=statement), self.assertRaises(CompileError):
                compile_source(
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]',
                    experimental_functions=True,
                )

        for statement, message in (
            ('value = items["0"]', "list index requires an integer"),
            ('value = items[toNumber("-1")]', "list index out of range"),
            ("value = items[2]", "list index out of range"),
            ('push("not a list", 1)', "push requires a list"),
            ('insert("not a list", 0, 1)', "insert requires a list"),
            ('insert(items, "0", 1)', "list index requires an integer"),
            ('insert(items, toNumber("-1"), 1)', "list index out of range"),
            ("insert(items, 2, 1)", "list index out of range"),
            ('value = removeAt("not a list", 0)', "removeAt requires a list"),
            ('value = removeAt(items, "0")', "list index requires an integer"),
            ('value = removeAt(items, toNumber("-1"))', "list index out of range"),
            ("value = removeAt(items, 1)", "list index out of range"),
            ('sort("not a list")', "sort requires a list"),
            ('sortDescending("not a list")', "sortDescending requires a list"),
            ('find("not a list", 1)', "find requires a list"),
        ):
            with self.subTest(statement=statement):
                source = (
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]'
                )
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), output)

        for name in ("sort", "sortDescending"):
            for setup in (
                '[items[0] = true]→',
                '[items[0] = toNumber("1")]→[push(items, "x")]→',
            ):
                source = (
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'{setup}[{name}(items)]→[end]'
                )
                with self.subTest(name=name, setup=setup), self.assertRaisesRegex(
                    RuntimeError_,
                    f"{name} requires a list containing only numbers or only strings",
                ):
                    execute(compile_source(source, experimental_functions=True), io.StringIO())

        for statement in (
            "insert(items, 0)",
            "insert(items, 0, 1, 2)",
            "removeAt(items)",
            "removeAt(items, 0, 1)",
            "sort()",
            "sort(items, 1)",
            "sortDescending()",
            "sortDescending(items, 1)",
            "find(items)",
            "find(items, 1, 2)",
        ):
            with self.subTest(statement=statement):
                source = (
                    '[☕ = 0]\n[start]→[items = split("x", "")]→'
                    f'[{statement}]→[end]'
                )
                with self.assertRaises(CompileError):
                    compile_source(source, experimental_functions=True)

        invalid_target = (
            '[☕ = 0]\n[start]→[items = "not a list"]→[items[0] = 3]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "indexed assignment requires a list"):
            execute(compile_source(invalid_target, experimental_functions=True), io.StringIO())

        invalid_join = (
            '[☕ = 0]\n[start]→[items = split("a", "")]→[push(items, 1)]→'
            '[joined = join(items, ",")]→[end]'
        )
        with self.assertRaisesRegex(RuntimeError_, "join requires a list of strings"):
            execute(compile_source(invalid_join, experimental_functions=True), io.StringIO())

    def test_experimental_split_and_join_require_supported_values_and_arity(self):
        for expression, message in (
            ('split(42, ",")', "split requires two strings"),
            ('join("text", ",")', "join requires a list of strings"),
            ('join(split("a", ","), 42)', "join separator requires a string"),
        ):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[value = {expression}]→[chirp("not reached")]→[end]'
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "")
        for expression in ('split("a")', 'join(split("a", ","))'):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[value = {expression}]→[end]'
                with self.assertRaises(CompileError):
                    compile_source(source, experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[split("a", ",")]→[end]')

    def test_experimental_length_counts_literal_and_concatenated_strings_without_output_by_itself(self):
        for expression, expected in (
            ('""', 0), ('"coffee"', 6), ('" a b "', 5),
            ('"a+b" + "+c"', 5), (r'"quote\""', 6), (r'"\n\t"', 2),
            ('"true"', 4), ('"42"', 2),
        ):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[length("discarded")]→[count = length({expression})]→[next = count + 1]→[chirp(count)]→[chirp(next)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), f"{expected}\n{expected + 1}\n")

    def test_experimental_length_uses_codepoints_not_bytes_utf16_width_or_grapheme_clusters(self):
        for text, escaped, expected in (
            ("あ", r"\u{3042}", 1),
            ("é", r"\u{E9}", 1),
            ("e\u0301", r"e\u{301}", 2),
            ("🕷", r"\u{1F577}", 1),
            ("🕷️", r"\u{1F577}\u{FE0F}", 2),
            ("🇯🇵", r"\u{1F1EF}\u{1F1F5}", 2),
            ("👨‍👩‍👧‍👦", r"\u{1F468}\u{200D}\u{1F469}\u{200D}\u{1F467}\u{200D}\u{1F466}", 7),
        ):
            with self.subTest(text=text):
                source = f'[☕ = 0]\n[start]→[text = "{escaped}"]→[count = length(text)]→[chirp(count)]→[chirp(text)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), f"{expected}\n{text}\n")
                self.assertGreater(len(text.encode("utf-8")), expected)

    def test_experimental_length_rejects_non_strings_before_assignment(self):
        for expression in ("42", "true", "false", "20 + 22", "missing"):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[local count = 99]→[count = length({expression})]→[chirp("not reached")]→[end]'
                output = io.StringIO()
                observation = io.StringIO()
                message = "undefined variable" if expression == "missing" else "length requires a string"
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[count = length({expression})]") + 1)
                final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
                self.assertIn('[raw] "count"=[raw] "99"', final_frame)
                self.assertNotIn("finished", observation.getvalue())
        with self.assertRaisesRegex(RuntimeError_, "length requires a string"):
            execute(compile_source("[☕ = 0]\n[start]→[length(true)]→[end]", experimental_functions=True), io.StringIO())

    def test_experimental_length_preserves_long_input_and_observes_trim_and_to_string_separately(self):
        for length in (9999, 10000, 10001):
            with self.subTest(length=length):
                text = "あ" * (length - 1) + "🕷"
                original = "\u3000" + text + "\u00a0"
                source = "[☕ = 0]\n" + _eat_map(
                    "food", "[raw_count = length(food)]→[cleaned = trim(food)]→[count = length(cleaned)]→"
                    "[shown = toString(cleaned)]→[shown_count = length(shown)]→"
                    "[chirp(raw_count)]→[chirp(count)]→[chirp(shown_count)]→[chirp(food)]→[end]", "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(original + "\n"))
                self.assertEqual(output.getvalue(), f"{length + 2}\n{length}\n{min(length, 10000)}\n{original}\n")

    def test_experimental_length_preserves_parameter_local_and_shared_name_resolution(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[n = toString(n)]→[n = length(n)]→[chirp(n)]→'
            '[temp = length("web temp " + web text)]→[chirp(temp)]→[local text = "local"]→'
            '[text = length(text)]→[chirp(text)]→[web text = length(text)]→[return]\n'
            '[start]→[text = " ab "]→[f(42)]→[chirp(text)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "text"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "2\n13\n5\n4\n")
        source = (
            '[☕ = 0]\nfunction unused()\n[function start]→[length("prefix " + web temp)]→[return]\n'
            'function f()\n[function start]→[temp = "a"]→[return]\n'
            '[start]→[f()]→[count = length(temp)]→[chirp(count)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertNotIn("temp", program.functions[1].execution_map.local_names)
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_length_numeric_results_work_with_functions_and_nested_local_scopes(self):
        source = (
            "[☕ = 0]\nfunction measure(n) returns\n"
            "[function start]→[temp = toString(n)]→[count = length(temp)]→[inner(n + 1)]→[return count]\n"
            "function inner(n)\n"
            "[function start]→[temp = toString(n)]→[temp = length(temp)]→[chirp(temp)]→[return]\n"
            "[start]→[answer = measure(42)]→[chirp(answer)]→[answer = measure(999)]→[chirp(answer)]→"
            "[inner(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "2\n2\n4\n3\n1\n")

    def test_experimental_length_numeric_results_require_explicit_comparison_in_conditions(self):
        for text, expected in (("", "empty\n"), ("a", "text\n")):
            with self.subTest(text=text):
                diagram = _eat_map(
                    "unused", '[chirp("empty")]→[end]', '[chirp("text")]→[end]',
                    before=f'[food = "{text}"]→[count = length(food)]',
                )
                diagram = diagram.replace("[eat 🪰 as unused]", "[if(count == 0)]")
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                output = io.StringIO()
                execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected)
        diagram = _eat_map("unused", "[end]", "[end]", before='[count = length("a")]')
        diagram = diagram.replace("[eat 🪰 as unused]", "[if(count)]")
        diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())

    def test_experimental_length_validates_arity_literals_and_reserves_name_only_in_experimental_mode(self):
        for box in ("length()", 'length("a", "b")', r'length("\q")', "length = 7"):
            with self.subTest(box=box), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{box}]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\nfunction length(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[count = length(" a ")]→[end]')
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[length = 7]→[chirp(length)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_length_example_handles_unicode_empty_input_eof_and_cli_step(self):
        path = ROOT / "examples" / "input_length.dso"
        input_path = ROOT / "examples" / "input_trim.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "4\n2\n"),
            ("🕷️\n", "2\n2\n"), ("  e\u0301  \n", "6\n2\n"),
            ("\n", "0\n0\n"), ("abc\r\n", "3\n3\n"), ("abc", "3\n3\n"), ("", "done\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn("length(cleaned)", result.stdout)
                else:
                    self.assertEqual(result.stdout, "4\n2\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "4\n2\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("raw_count=4", result.stderr)
        self.assertIn("count=2", result.stderr)

    def test_experimental_trim_round_trip_preserves_original_and_integer_conversion_rules(self):
        source = (
            '[☕ = 0]\n[start]→[food = " 42 "]→[before = canConvertToNumber(food)]→[chirp(before)]→'
            "[cleaned = trim(food)]→[after = canConvertToNumber(cleaned)]→[chirp(after)]→"
            "[number = toNumber(cleaned)]→[chirp(number)]→[chirp(food)]→[chirp(cleaned)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\ntrue\n42\n 42 \n42\n")

    def test_experimental_trim_removes_all_unicode_white_space_and_preserves_internal_space(self):
        codepoints = (
            *range(0x09, 0x0E), 0x20, 0x85, 0xA0, 0x1680,
            *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000,
        )
        self.assertEqual(len(codepoints), 25)
        self.assertEqual(set(map(ord, TRIM_WHITE_SPACE)), set(codepoints))
        for codepoint in codepoints:
            with self.subTest(codepoint=hex(codepoint)):
                space = f"\\u{{{codepoint:X}}}"
                source = f'[☕ = 0]\n[start]→[text = trim("{space}a{space}b{space}")]→[chirp(text)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "a" + chr(codepoint) + "b\n")
        spaces = "".join(f"\\u{{{codepoint:X}}}" for codepoint in codepoints)
        for expression in ('""', f'"{spaces}"', f'"{spaces}coffee{spaces}"'):
            with self.subTest(expression=expression):
                output = io.StringIO()
                execute(compile_source(
                    f"[☕ = 0]\n[start]→[text = trim({expression})]→[chirp(text)]→[end]",
                    experimental_functions=True,
                ), output)
                self.assertEqual(output.getvalue(), "coffee\n" if "coffee" in expression else "\n")

    def test_experimental_trim_does_not_remove_non_white_space_or_normalize_unicode(self):
        for codepoint in (
            0x08, 0x0E, *range(0x1C, 0x20), 0x84, 0x86, 0x9F, 0xA1,
            0x167F, 0x1681, 0x180E, 0x1FFF, 0x200B, 0x2027, 0x202A,
            0x202E, 0x2030, 0x205E, 0x2060, 0x2FFF, 0x3001, 0xFEFF,
        ):
            with self.subTest(codepoint=hex(codepoint)):
                char = f"\\u{{{codepoint:X}}}"
                source = f'[☕ = 0]\n[start]→[text = trim(" {char} coffee {char} ")]→[chirp(text)]→[end]'
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), chr(codepoint) + " coffee " + chr(codepoint) + "\n")
        source = r'[start]→[text = trim(" e\u{301}\u{1F577}\u{FE0F} ")]→[chirp(text)]→[end]'
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n" + source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "e\u0301🕷️\n")

    def test_experimental_trim_rejects_non_strings_before_assignment_or_output(self):
        for expression in ("42", "true", "false", "20 + 22", "missing"):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[local text = "unchanged"]→[text = trim({expression})]→[chirp("not reached")]→[end]'
                output = io.StringIO()
                observation = io.StringIO()
                message = "undefined variable" if expression == "missing" else "trim requires a string"
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[text = trim({expression})]") + 1)
                final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
                self.assertIn('[raw] "text"=[raw] "unchanged"', final_frame)
                self.assertNotIn("finished", observation.getvalue())
        with self.assertRaisesRegex(RuntimeError_, "trim requires a string"):
            execute(compile_source("[☕ = 0]\n[start]→[trim(true)]→[end]", experimental_functions=True), io.StringIO())

    def test_experimental_trim_supports_concatenation_and_does_not_write_by_itself(self):
        source = (
            '[☕ = 0]\n[start]→[trim(" discarded ")]→[text = trim(" a+b " + " c ")]→'
            '[chirp(text)]→[copy = trim(text)]→[chirp(copy)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "a+b  c\na+b  c\n")
        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(compile_source(
                '[☕ = 0]\n[start]→[text = trim(" 42 ")]→[answer = text + 1]→[end]',
                experimental_functions=True,
            ), io.StringIO())

    def test_experimental_trim_preserves_scopes_and_collects_only_real_shared_references(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[temp = trim(" web temp " + web suffix)]→[chirp(temp)]→'
            '[n = toString(n)]→[n = trim(n)]→[chirp(n)]→[local suffix = " local "]→'
            '[suffix = trim(suffix)]→[chirp(suffix)]→[web suffix = trim(suffix)]→[return]\n'
            '[start]→[suffix = " global "]→[f(42)]→[f(43)]→[chirp(suffix)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "suffix"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "web temp  global\n42\nlocal\nweb temp global\n43\nlocal\nglobal\n")
        source = (
            '[☕ = 0]\nfunction unused()\n[function start]→[trim("literal " + web temp)]→[return]\n'
            'function f()\n[function start]→[temp = " shared "]→[return]\n'
            '[start]→[f()]→[cleaned = trim(temp)]→[chirp(cleaned)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertNotIn("temp", program.functions[1].execution_map.local_names)
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "shared\n")

    def test_experimental_trim_preserves_long_input_and_keeps_to_string_limit_separate(self):
        for length in (9999, 10000, 10001):
            with self.subTest(length=length):
                text = "あ" * (length - 1) + "🕷"
                source = "[☕ = 0]\n" + _eat_map(
                    "food", "[cleaned = trim(food)]→[shown = toString(cleaned)]→"
                    "[chirp(cleaned)]→[chirp(shown)]→[chirp(food)]→[end]", "[end]",
                )
                output = io.StringIO()
                original = "\u3000 " + text + "\u00a0"
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(original + "\n"))
                cleaned, shown, saved = output.getvalue().splitlines()
                self.assertEqual(cleaned, text)
                self.assertEqual(len(cleaned), length)
                self.assertEqual(shown, text if length <= 10000 else text[:9999] + "…")
                self.assertEqual(saved, original)

    def test_experimental_trim_validates_arity_literals_and_reserves_name_only_in_experimental_mode(self):
        for box in ("trim()", 'trim("a", "b")', r'trim("\q")', "trim = 7"):
            with self.subTest(box=box), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{box}]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\nfunction trim(n)\n[function start]→[return]\n[start]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[text = trim(" a ")]→[end]')
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[trim = 7]→[chirp(trim)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_trim_example_handles_input_invalid_values_eof_and_cli_step(self):
        path = ROOT / "examples" / "input_trim.dso"
        input_path = ROOT / "examples" / "input_trim.txt"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        for text, expected in (
            (input_path.read_text(encoding="utf-8"), "42\n"), ("\t-12\u00a0\n", "-12\n"),
            ("  not number  \n", "not integer\n"), (" \t \n", "not integer\n"),
            ("\n", "not integer\n"), ("", "done\n"),
            ("\u200b42\u200b\n", "not integer\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                execute(program, output, input_stream=io.StringIO(text))
                self.assertEqual(output.getvalue(), expected)
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                arguments = [sys.executable, str(CLI), command, str(path), "--experimental-functions"]
                if command == "run":
                    arguments += ["--input-file", str(input_path)]
                result = subprocess.run(arguments, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn("trim(food)", result.stdout)
                else:
                    self.assertEqual(result.stdout, "42\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(input_path), "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "42\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("cleaned=42", result.stderr)

    def test_experimental_builtin_results_can_be_addition_operands_in_cli(self):
        path = ROOT / "examples" / "builtin_addition.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "score: 42\n6 chars\n43\n")

    def test_experimental_addition_chain_example_runs_with_cli(self):
        path = ROOT / "examples" / "addition_chain.dso"
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "score: 40+2\n42\n6\ncoffee\n")

    def test_experimental_discarded_builtin_call_accepts_addition_arguments(self):
        source = '[☕ = 0]\n[start]→[length(toString(4) + "2")]→[chirp("ok")]→[end]'
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "ok\n")

    def test_experimental_string_concatenation_evaluates_literals_and_addition_chains(self):
        for expression, expected in (
            ('"hello " + "coffee"', "hello coffee"),
            ('"" + ""', ""), ('"a+b"', "a+b"), ('"a+b" + "+c"', "a+b+c"),
            ('"score: " + toString(42)', "score: 42"),
            ('"score: " + toString(40) + "+" + toString(2)', "score: 40+2"),
            ('"left" + "" + "right"', "leftright"),
            ('toString(length(trim(" coffee "))) + " chars"', "6 chars"),
            (r'"quote\"+" + "\\end"', 'quote"+\\end'),
            (r'"line\n" + "\u{1F577}"', "line\n🕷"),
            ('20 + 20 + 2', "42"),
            ('toNumber("1" + "2" + "3") + length("x") + 1', "125"),
            ('true', "true"),
        ):
            with self.subTest(expression=expression):
                source = f"[☕ = 0]\n[start]→[text = {expression}]→[copy = text]→[chirp(copy)]→[chirp({expression})]→[end]"
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), (expected + "\n") * 2)

    def test_experimental_string_concatenation_rejects_mixed_types_before_assignment(self):
        for expression in (
            '"42" + 1', '1 + "42"', '"yes" + true', 'false + "no"', "true + false",
            '"42" + "0" + 1', '1 + 2 + "42"', '"42" + 1 + toNumber("invalid")',
        ):
            with self.subTest(expression=expression):
                source = f'[☕ = 0]\n[start]→[answer = "unchanged"]→[answer = {expression}]→[chirp("not reached")]→[end]'
                output = io.StringIO()
                observation = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values") as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index(f"[answer = {expression}]") + 1)
                final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
                self.assertIn('[raw] "answer"=[raw] "unchanged"', final_frame)
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_string_concatenation_validates_each_literal_and_rejects_malformed_chains(self):
        for box in (
            r'text = "\q" + "ok"', r'text = "ok" + "\q"',
            r'chirp("ok" + "\u{D800}")', r'text = toString("ok" + "fine" + "\q")',
            'text = "a" + + "c"', 'text = "a" + "b" +',
        ):
            with self.subTest(box=box), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{box}]→[end]", experimental_functions=True)
        for box in (
            'text = "hello"', 'text = "a" + "b"', 'number = 1 + 2 + 3',
            'chirp("a" + "b")',
        ):
            with self.subTest(normal_mode=box), self.assertRaises(CompileError):
                compile_source(f"[☕ = 0]\n[start]→[{box}]→[end]")
        with self.assertRaises(CompileError):
            compile_source(
                "[☕ = 0]\nfunction f(n) returns\n[function start]→[return n]→"
                "[start]→[answer = f(1 + + 2)]→[end]",
                experimental_functions=True,
            )
    def test_experimental_string_concatenation_is_available_to_value_builtins_and_predicates(self):
        for builtin, expression, expected in (
            ("toNumber", '"4" + "2"', "42"),
            ("canConvertToNumber", '"+4" + "2"', "true"),
            ("canConvertToNumber", '"4+" + "2"', "false"),
            ("toString", '"web temp+" + "coffee"', "web temp+coffee"),
            ("toNumber", 'toString(4) + "2"', "42"),
            ("toString", 'length(trim(" a ")) + 0', "1"),
        ):
            with self.subTest(builtin=builtin):
                source = f"[☕ = 0]\n[start]→[answer = {builtin}({expression})]→[chirp(answer)]→[end]"
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\n")
        for kind in ("if", "while"):
            with self.subTest(kind=kind):
                diagram = _eat_map("unused", '[chirp("yes")]→[end]', '[chirp("no")]→[end]')
                diagram = diagram.replace("[eat 🪰 as unused]", f'[{kind}(canConvertToNumber("4" + "2"))]')
                diagram = diagram.replace("[input]", "[true]").replace("[done]", "[false]")
                output = io.StringIO()
                execute(compile_source("[☕ = 1]\n" + diagram, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "yes\n")
                if kind == "while":
                    with self.assertRaisesRegex(RuntimeError_, "caffeine"):
                        execute(compile_source("[☕ = 0]\n" + diagram, experimental_functions=True), io.StringIO())

    def test_experimental_string_concatenation_preserves_scope_and_shared_self_reference(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            '[function start]→[temp = "local"]→[label = toString("web temp+" + web suffix)]→'
            '[chirp(label)]→[chirp("prefix " + web suffix)]→[n = toString(n)]→[n = n + "!"]→'
            '[local suffix = web suffix + "?"]→[suffix = suffix + "!"]→[chirp(suffix)]→'
            '[web suffix = suffix + "!"]→[chirp(web suffix)]→[chirp(n)]→[return]\n'
            '[start]→[suffix = "global"]→[f(42)]→[chirp(suffix)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "label", "suffix"})
        output = io.StringIO()
        observation = io.StringIO()
        execute(program, output, observation=observation)
        self.assertEqual(output.getvalue(), "web temp+global\nprefix global\nglobal?!\nglobal!\n42!\nglobal!\n")
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertNotIn('[raw] "temp"=', final_frame)
        self.assertIn('[raw] "suffix"=[raw] "global!"', final_frame)

    def test_experimental_string_concatenation_collects_only_unquoted_shared_references(self):
        for box in (
            'label = "prefix+" + web temp',
            'label = toString("prefix+" + web temp)',
            'chirp("prefix+" + web temp)',
        ):
            with self.subTest(box=box):
                source = (
                    f"[☕ = 0]\nfunction unused()\n[function start]→[{box}]→[return]\n"
                    "function f()\n[function start]→[temp = 7]→[return]\n"
                    "[start]→[f()]→[chirp(temp)]→[end]"
                )
                program = compile_source(source, experimental_functions=True)
                self.assertNotIn("temp", program.functions[1].execution_map.local_names)
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), "7\n")
        source = (
            '[☕ = 0]\nfunction f()\n[function start]→[prefix = "a"]→[temp = 7]→'
            '[label = prefix + "web temp"]→[chirp(label)]→[return]\n'
            '[start]→[f()]→[chirp(temp)]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        self.assertIn("temp", program.functions[0].execution_map.local_names)
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(program, io.StringIO())

    def test_experimental_string_concatenation_keeps_nested_call_values_independent(self):
        source = (
            "[☕ = 0]\nfunction inner(n)\n"
            '[function start]→[temp = toString(n)]→[temp = "inner " + temp]→[chirp(temp)]→[return]\n'
            "function outer(n)\n"
            '[function start]→[temp = toString(n)]→[temp = "outer " + temp]→[inner(n + 1)]→[chirp(temp)]→[return]\n'
            "[start]→[outer(1)]→[outer(3)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "inner 2\nouter 1\ninner 4\nouter 3\n")

    def test_experimental_string_concatenation_preserves_long_input_and_only_to_string_truncates(self):
        for length in (9999, 10000, 10001):
            with self.subTest(length=length):
                text = "あ" * (length - 1) + "🕷"
                source = "[☕ = 0]\n" + _eat_map(
                    "food", '[joined = food + "!"]→[shown = toString(joined)]→'
                    "[chirp(joined)]→[chirp(shown)]→[chirp(food)]→[end]", "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
                joined, shown, original = output.getvalue().splitlines()
                self.assertEqual(joined, text + "!")
                self.assertEqual(len(joined), length + 1)
                self.assertEqual(shown, joined if len(joined) <= 10000 else joined[:9999] + "…")
                self.assertEqual(len(shown), min(length + 1, 10000))
                self.assertEqual(original, text)

    def test_experimental_string_concatenation_example_works_with_cli_check_map_run_and_step(self):
        path = ROOT / "examples" / "string_concatenation.dso"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions"],
                    text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                if command == "check":
                    self.assertEqual(result.stdout, "")
                elif command == "map":
                    self.assertIn("Function describe", result.stdout)
                    self.assertIn('"score: " + text', result.stdout)
                else:
                    self.assertEqual(result.stdout, "score: 42\ncoffee time\n42\n")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--spidercam-step"],
            input="\n" * 40, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "score: 42\ncoffee time\n42\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("status=coffee time", result.stderr)
        result = subprocess.run(
            [sys.executable, str(CLI), "check", str(path)], text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 2)

    def test_experimental_string_conversion_formats_scalars_and_preserves_literal_text(self):
        for expression, expected in (
            ("0", "0"), ("20 + 22", "42"), ("true", "true"), ("false", "false"),
            ('""', ""), ('"  web temp  "', "  web temp  "),
            ('"line\\nnext"', "line\nnext"), ('"\\u{1F577}"', "🕷"),
        ):
            with self.subTest(expression=expression):
                source = f"[☕ = 0]\n[start]→[text = toString({expression})]→[chirp(text)]→[end]"
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected + "\n")
        source = (
            "[☕ = 0]\n" + _eat_map(
                "food", "[number = toNumber(food)]→[text = toString(number)]→[chirp(text)]→[end]", "[end]",
            )
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("-12\n"))
        self.assertEqual(output.getvalue(), "-12\n")

    def test_experimental_string_conversion_enforces_exact_codepoint_limit_without_changing_input(self):
        for character in ("a", "あ"):
            for length in (9999, 10000, 10001):
                with self.subTest(character=character, length=length):
                    text = character * length
                    source = "[☕ = 0]\n" + _eat_map(
                        "food", "[text = toString(food)]→[copy = toString(text)]→"
                        "[chirp(copy)]→[chirp(food)]→[end]", "[end]",
                    )
                    output = io.StringIO()
                    execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
                    converted, original = output.getvalue().splitlines()
                    expected = text if length <= 10000 else character * 9999 + "…"
                    self.assertEqual(converted, expected)
                    self.assertEqual(len(converted), min(length, 10000))
                    self.assertEqual(original, text)
                    if character == "あ":
                        self.assertEqual(len(converted.encode("utf-8")), len(converted) * 3)

    def test_experimental_string_conversion_uses_codepoints_and_handles_empty_input(self):
        for text, expected in (
            ("", ""), ("a" * 9998 + "🕷️", "a" * 9998 + "🕷️"),
            ("a" * 9999 + "🕷️", "a" * 9999 + "…"),
        ):
            with self.subTest(text_length=len(text)):
                source = "[☕ = 0]\n" + _eat_map("food", "[text = toString(food)]→[chirp(text)]→[end]", "[end]")
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text + "\n"))
                self.assertEqual(output.getvalue(), expected + "\n")
                self.assertEqual(len(expected), min(len(text), 10000))

    def test_experimental_string_conversion_targets_parameters_locals_and_shared_values(self):
        source = (
            "[☕ = 0]\nfunction f(n)\n"
            "[function start]→[n = toString(n)]→[chirp(n)]→[temp = toString(false)]→[chirp(temp)]→"
            "[web n = toString(n)]→[return]\n"
            "[start]→[web n = 100]→[local n = toString(n + 1)]→[chirp(n)]→"
            "[f(42)]→[chirp(n)]→[chirp(web n)]→[end]"
        )
        output = io.StringIO()
        observation = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp"})
        execute(program, output, observation=observation)
        self.assertEqual(output.getvalue(), "101\n42\nfalse\n101\n100\n")
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertNotIn('[raw] "temp"=', final_frame)
        self.assertIn('[raw] "n"=[raw] "101"', final_frame)

    def test_experimental_string_conversion_returns_text_and_does_not_write_by_itself(self):
        source = (
            "[☕ = 0]\n[start]→[toString(true)]→[text = toString(42)]→"
            "[valid = canConvertToNumber(text)]→[chirp(valid)]→[number = toNumber(text)]→[chirp(number)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n42\n")
        source = (
            "[☕ = 0]\n[start]→[text = toString(42)]→[answer = text + 1]→[end]"
        )
        with self.assertRaisesRegex(RuntimeError_, "addition requires numeric values"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_string_conversion_does_not_collect_names_in_literal_text(self):
        source = (
            "[☕ = 0]\nfunction f()\n"
            '[function start]→[temp = 7]→[label = toString("web temp")]→[chirp(label)]→[return]\n'
            "[start]→[f()]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "label"})
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(program, output)
        self.assertEqual(output.getvalue(), "web temp\n")

    def test_experimental_string_conversion_validates_arity_names_and_remains_opt_in(self):
        for body in ("[toString()]", "[text = toString(1, 2)]",
                     "[toString = 1]", "[local toString = 1]"):
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→{body}→[end]", experimental_functions=True)
        with self.assertRaisesRegex(CompileError, "invalid or reserved"):
            compile_source("[☕ = 0]\nfunction toString()\n[function start]→[return]\n[start]→[end]",
                           experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\n[start]→[text = toString(42)]→[end]")
        output = io.StringIO()
        execute(compile_source("[☕ = 0]\n[start]→[toString = 7]→[chirp(toString)]→[end]"), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_string_conversion_text_is_not_a_boolean_function_argument(self):
        prefix = "[start]→[text = toString(false)]→"
        source = (
            f"[☕ = 0]\n{prefix}[if(text)]─[true]→[end]\n"
            + " " * len(prefix) + "│\n" + " " * len(prefix) + "[false]\n"
            + " " * len(prefix) + "↓\n" + " " * len(prefix) + "[end]"
        )
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())
        source = (
            "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
            '[start]→[text = toString(42)]→[answer = identity(text)]→[chirp(answer)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "42\n")

    def test_experimental_string_conversion_missing_value_reports_box_and_prior_local_value(self):
        source = "[☕ = 0]\n[start]→[local text = toString(7)]→[text = toString(missing)]→[end]"
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing") as caught:
            execute(compile_source(source, experimental_functions=True), io.StringIO(), observation=observation)
        self.assertEqual(caught.exception.diagnostic.row, 2)
        self.assertEqual(caught.exception.diagnostic.offset, source.splitlines()[1].index("[text = toString(missing)]") + 1)
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('[raw] "text"=[raw] "7"', final_frame)
        self.assertNotIn("finished", observation.getvalue())

    def test_experimental_string_conversion_example_works_with_cli_check_map_run_and_step(self):
        path = ROOT / "examples" / "string_conversion.dso"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, "42\ntrue\n42\nfalse\n")
                elif command == "map":
                    self.assertIn("[text = toString(n)]", result.stdout)
                    self.assertIn("[local answer = toString(20 + 22)]", result.stdout)
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--spidercam-step"],
            input="\n" * 40, capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "42\ntrue\n42\nfalse\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("function: describe", result.stderr)
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("function declarations are not supported", result.stderr)

    def test_experimental_integer_conversion_accepts_signed_integers_and_exact_digit_boundary(self):
        for text, expected in (
            ("0", 0), ("+0", 0), ("-0", 0), ("42", 42), ("-12", -12),
            ("+" + "9" * 34, int("9" * 34)), ("-" + "9" * 34, -int("9" * 34)),
        ):
            with self.subTest(text=text):
                self.assertEqual(convert_integer(text), expected)
                source = "[☕ = 0]\n" + _eat_map(
                    "food", "[valid = canConvertToNumber(food)]→[chirp(valid)]→"
                    "[number = toNumber(food)]→[chirp(number)]→[end]", "[end]",
                )
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output,
                        input_stream=io.StringIO(text + "\n"))
                self.assertEqual(output.getvalue(), f"true\n{expected}\n")

    def test_experimental_integer_conversion_rejects_noninteger_and_malformed_text_consistently(self):
        for text in (
            "", " 12", "12 ", "12abc", "00", "0012", "-01", "+01", "3.14", ".5", "5.",
            "1e3", "1E+3", "1e", "1e+", "NaN", "Infinity", "0x10", "1_000",
            "１２", "١٢", "++1", "+-1", "1\n", "9" * 35, "1" + "0" * 34,
        ):
            with self.subTest(text=text):
                self.assertIsNone(convert_integer(text))
                literal = '"' + text.replace("\n", "\\n") + '"'
                source = (
                    f"[☕ = 0]\n[start]→[valid = canConvertToNumber({literal})]→[chirp(valid)]→"
                    f'[number = toNumber({literal})]→[chirp("after")]→[end]'
                )
                output = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, "toNumber requires") as caught:
                    execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "false\n")
                self.assertEqual(caught.exception.diagnostic.row, 2)
                self.assertIn("34 digits", caught.exception.diagnostic.hint)

    def test_experimental_integer_conversion_numbers_are_unchanged_and_booleans_are_not_numbers(self):
        self.assertEqual(convert_integer(42), 42)
        self.assertIsNone(convert_integer(True))
        self.assertIsNone(convert_integer(False))
        source = (
            "[☕ = 0]\n[start]→[number = toNumber(20 + 22)]→[chirp(number)]→"
            "[valid = canConvertToNumber(number)]→[chirp(valid)]→"
            "[copy = valid]→[chirp(copy)]→[valid = canConvertToNumber(false)]→[chirp(valid)]→[end]"
        )
        output = io.StringIO()
        observation = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, observation=observation)
        self.assertEqual(output.getvalue(), "42\ntrue\ntrue\nfalse\n")
        self.assertIn('[raw] "valid"=[raw] "false"', observation.getvalue())
        for body, message in (
            ("[number = toNumber(true)]", "toNumber requires"),
            ("[number = true + 1]", "addition requires numeric"),
            ("[number = identity(true)]", "addition requires numeric"),
        ):
            with self.subTest(body=body):
                source = (
                    "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n + 1]\n"
                    f"[start]→{body}→[end]"
                )
                with self.assertRaisesRegex(RuntimeError_, message):
                    execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_integer_conversion_targets_follow_local_parameter_and_shared_rules(self):
        source = (
            "[☕ = 0]\nfunction f(n) returns\n"
            "[function start]→[n = toNumber(n + 1)]→[local temp = toNumber(n)]→"
            "[temp = toNumber(temp + 1)]→[web n = toNumber(n + 1)]→[return temp]\n"
            "[start]→[web n = 100]→[answer = f(10)]→[chirp(answer)]→[chirp(n)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "12\n101\n")
        source = (
            "[☕ = 0]\nfunction f() returns\n"
            '[function start]→[temp = toNumber("7")]→[return temp]\n'
            "[start]→[answer = f()]→[chirp(answer)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp"})

    def test_experimental_integer_conversion_string_literals_do_not_collect_shared_names(self):
        source = (
            "[☕ = 0]\nfunction f()\n"
            '[function start]→[temp = 7]→[valid = canConvertToNumber("web temp")]→[return]\n'
            "[start]→[f()]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "valid"})
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(program, io.StringIO())

    def test_experimental_integer_conversion_requires_one_argument_and_reserved_builtin_names(self):
        for body in (
            "[toNumber()]", "[toNumber(1, 2)]", "[n = canConvertToNumber()]",
            "[n = canConvertToNumber(1, 2)]", "[n = toNumber(missing())]",
        ):
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    compile_source(f"[☕ = 0]\n[start]→{body}→[end]", experimental_functions=True)
        for name in ("toNumber", "canConvertToNumber", "true", "false"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(CompileError, "reserved"):
                    compile_source(f"[☕ = 0]\n[start]→[{name} = 1]→[end]", experimental_functions=True)
        with self.assertRaises(CompileError):
            compile_source('[☕ = 0]\n[start]→[number = toNumber("42")]→[end]')
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: true"):
            execute(compile_source("[☕ = 0]\n[start]→[chirp(true)]→[end]"), io.StringIO())

    def test_experimental_integer_conversion_predicates_and_boolean_variables_control_branches(self):
        for condition in ("valid", "canConvertToNumber(food)"):
            for text, expected in (("41\n", "42\n"), ("bad\n", "invalid\n")):
                with self.subTest(condition=condition, text=text):
                    prefix = "[start]→"
                    source = (
                        "[☕ = 0]\nfunction read_one()\n"
                        + _eat_map("web food", "[return]", "[return]", function=True)
                        + f'{prefix}[read_one()]→[valid = canConvertToNumber(food)]→[if({condition})]─[true]→'
                        '[number = toNumber(food)]→[number = number + 1]→[chirp(number)]→[end]\n'
                    )
                    column = len(prefix + "[read_one()]→[valid = canConvertToNumber(food)]→")
                    source += " " * column + "│\n" + " " * column + "[false]\n"
                    source += " " * column + "↓\n" + " " * column + '[chirp("invalid")]→[end]'
                    output = io.StringIO()
                    execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO(text))
                    self.assertEqual(output.getvalue(), expected)

    def test_experimental_integer_conversion_boolean_loops_keep_caffeine_rules(self):
        source = LOOP.read_text(encoding="utf-8")
        for original, replacement in (
            ("[web count = 0]", "[valid=true]"),
            ("[while (count < 3)]", "[while(valid)]"),
            ("[chirp(count)]", "[chirp(valid)]"),
            ("[count = count + 1]", "[valid=false]"),
        ):
            source = source.replace(original, replacement[:-1] + " " * (len(original) - len(replacement)) + "]")
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 9)
        self.assertEqual(output.getvalue(), "true\n")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted"):
            execute(compile_source(source.replace("[valid=false", "[valid=true "), experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n" * 10)

    def test_experimental_integer_conversion_shared_references_and_local_initializers_are_resolved(self):
        source = (
            "[☕ = 0]\nfunction initialize()\n[function start]→[food = 7]→[return]\n"
            "function unused()\n[function start]→[value = toNumber(web food)]→[return]\n"
            "[start]→[initialize()]→[local food = toNumber(food + 1)]→"
            "[chirp(food)]→[chirp(web food)]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertFalse(program.functions[0].execution_map.local_names)
        execute(program, output)
        self.assertEqual(output.getvalue(), "8\n7\n")

    def test_experimental_integer_conversion_example_works_with_cli_check_map_run_and_step(self):
        path = ROOT / "examples" / "input_numbers.dso"
        food = ROOT / "examples" / "input_number.txt"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                    input=food.read_text(encoding="utf-8"), capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, "41\n")
                elif command == "map":
                    self.assertIn("[valid = canConvertToNumber(food)]", result.stdout)
                    self.assertIn("[number = toNumber(food)]", result.stdout)
        for text, expected in (("-12\n", "-12\n"), ("bad\n", "not integer\n"), ("\n", "not integer\n"), ("", "done\n")):
            with self.subTest(text=text):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
                    input=text, capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, "")
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path), "--experimental-functions",
             "--input-file", str(food), "--spidercam-step"],
            input="\n" * 30, capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "41\n")
        self.assertIn("finished", result.stderr)
        self.assertIn("valid=true", result.stderr)

    def test_experimental_integer_conversion_failure_has_position_and_no_source_context_option(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid-number.dso"
            path.write_text('[☕ = 0]\n[start]→[number = toNumber("bad")]→[end]', encoding="utf-8")
            for options in ([], ["--no-source-context"]):
                with self.subTest(options=options):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path), "--experimental-functions", *options],
                        capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(":2:9", result.stderr)
                    self.assertIn("toNumber requires", result.stderr)
                    self.assertEqual(">>" in result.stderr, not options)

    def test_experimental_input_preserves_text_and_distinguishes_empty_line_from_eof(self):
        source = "[☕ = 0]\n" + _eat_map("food", "[chirp(food)]→[end]", '[chirp("done")]→[end]')
        program = compile_source(source, experimental_functions=True)
        self.assertTrue(program.uses_input)
        for text, expected in (
            ("hello\n", "hello\n"), ("\n", "\n"), ("", "done\n"),
            ("最後の餌", "最後の餌\n"), (" a \r\n", " a \n"),
            ("42\n", "42\n"), ("web count\n", "web count\n"),
        ):
            with self.subTest(text=text):
                output = io.StringIO()
                self.assertEqual(execute(program, output, input_stream=io.StringIO(text)), 0)
                self.assertEqual(output.getvalue(), expected)

    def test_experimental_input_is_shared_across_function_calls_and_eof_is_sticky(self):
        source = (
            "[☕ = 0]\nfunction read_one() returns\n"
            + _eat_map("food", "[chirp(food)]→[return 1]", '[chirp("done")]→[return 0]', function=True)
            + "[start]→[answer = read_one()]→[chirp(answer)]→[answer = read_one()]→[chirp(answer)]→"
            "[answer = read_one()]→[chirp(answer)]→[answer = read_one()]→[chirp(answer)]→[end]"
        )
        class CountingInput(io.StringIO):
            def __init__(self, text):
                super().__init__(text)
                self.reads = 0
            def readline(self, size=-1):
                self.reads += 1
                return super().readline(size)
        inputs = CountingInput("first\nlast")
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"food"})
        execute(program, output, input_stream=inputs)
        self.assertEqual(output.getvalue(), "first\n1\nlast\n1\ndone\n0\ndone\n0\n")
        self.assertEqual(inputs.reads, 3)

    def test_experimental_input_targets_parameters_explicit_locals_and_shared_values(self):
        for destination, preparation, expected in (
            ("food", "[local food = 99]→", "fly\n100\n"),
            ("web food", "[local food = 99]→", "99\nfly\n"),
        ):
            with self.subTest(destination=destination):
                source = (
                    "[☕ = 0]\nfunction read_one()\n"
                    + _eat_map(destination, "[chirp(food)]→[chirp(web food)]→[return]", "[return]",
                               function=True, before=preparation)
                )
                source += "[start]→[web food = 100]→[read_one()]→[end]"
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("fly\n"))
                self.assertEqual(output.getvalue(), expected)
        source = (
            "[☕ = 0]\nfunction read_one(food)\n"
            + _eat_map("food", "[chirp(food)]→[chirp(web food)]→[return]", "[return]", function=True)
            + "[start]→[web food = 100]→[read_one(3)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("fly\n"))
        self.assertEqual(output.getvalue(), "fly\n100\n")

    def test_experimental_input_done_does_not_initialize_or_change_target(self):
        for destination in ("food", "web food"):
            with self.subTest(destination=destination):
                source = "[☕ = 0]\n" + _eat_map(destination, "[end]", "[chirp(food)]→[end]")
                with self.assertRaisesRegex(RuntimeError_, "undefined variable: food"):
                    execute(compile_source(source, experimental_functions=True), io.StringIO(), input_stream=io.StringIO())
                source = "[☕ = 0]\n" + _eat_map(destination, "[end]", "[chirp(food)]→[end]", before="[food = 7]")
                output = io.StringIO()
                execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO())
                self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_input_destinations_collect_shared_names_statically(self):
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[food = 7]→[return]\n"
            + _eat_map("food", "[chirp(food)]→[end]", "[chirp(food)]→[end]", before="[f()]")
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertFalse(program.functions[0].execution_map.local_names)
        execute(program, output, input_stream=io.StringIO())
        self.assertEqual(output.getvalue(), "7\n")
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[food = 7]→[return]\n"
            "function unused()\n" + _eat_map("web food", "[return]", "[return]", function=True)
            + "[start]→[f()]→[chirp(food)]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertFalse(program.functions[0].execution_map.local_names)
        execute(program, output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_input_values_can_be_passed_to_string_functions_but_not_used_as_numbers(self):
        for body, expected_error in (
            ("[copy = food]→[chirp(copy)]→[end]", ""),
            ("[answer = food + 1]→[end]", "addition requires numeric values"),
            ("[answer = identity(food)]→[chirp(answer)]→[end]", ""),
        ):
            with self.subTest(body=body):
                source = "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                source += _eat_map("food", body, "[end]")
                output = io.StringIO()
                program = compile_source(source, experimental_functions=True)
                if expected_error:
                    with self.assertRaisesRegex(RuntimeError_, expected_error):
                        execute(program, output, input_stream=io.StringIO("42\n"))
                else:
                    execute(program, output, input_stream=io.StringIO("42\n"))
                    self.assertEqual(output.getvalue(), "42\n")
        prefix = "[start]→[read_one()]→"
        source = (
            "[☕ = 0]\nfunction read_one()\n"
            + _eat_map("web food", "[return]", "[return]", function=True)
            + f"{prefix}[if(food == 1)]─[true]→[end]\n"
            + " " * len(prefix) + "│\n" + " " * len(prefix) + "[false]\n"
            + " " * len(prefix) + "↓\n" + " " * len(prefix) + "[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("42\n"))
        self.assertEqual(output.getvalue(), "")

    def test_experimental_input_read_errors_and_missing_stream_have_box_diagnostics(self):
        source = "[☕ = 0]\n" + _eat_map("food", "[end]", "[end]")
        program = compile_source(source, experimental_functions=True)
        class BrokenInput(io.StringIO):
            def readline(self, size=-1):
                raise OSError("read broke")
        for inputs, message in ((None, "input stream"), (BrokenInput(), "input failed")):
            with self.subTest(inputs=inputs):
                observation = io.StringIO()
                with self.assertRaisesRegex(RuntimeError_, message) as caught:
                    execute(program, io.StringIO(), input_stream=inputs, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 4)
                self.assertIn("No input value was assigned", caught.exception.diagnostic.hint)
                self.assertNotIn("finished", observation.getvalue())

    def test_experimental_input_control_stream_must_be_separate(self):
        source = "[☕ = 0]\n" + _eat_map("food", "[end]", "[end]")
        inputs = io.StringIO("\nfly\n")
        with self.assertRaisesRegex(ValueError, "separate"):
            execute(compile_source(source, experimental_functions=True), io.StringIO(),
                    input_stream=inputs, step_input=inputs, observation=io.StringIO())
        self.assertEqual(inputs.tell(), 0)

    def test_experimental_input_validates_labels_and_remains_opt_in(self):
        valid = "[☕ = 0]\n" + _eat_map("food", "[end]", "[end]")
        with self.assertRaises(CompileError):
            compile_source(valid)
        for invalid, expected in (
            (valid.replace("[done]", "[input]"), "done exit missing"),
            (valid.replace("[input]", "[true]"), "input or done label"),
            (valid.replace("[input]", "[ input]"), "padding spaces"),
            (valid.replace("as food", "as local food"), "unsupported or invalid"),
            (valid.replace("as food", "as return"), "reserved"),
            (valid.replace("[eat 🪰 as food]", "[if(true)]"), "true or false label"),
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(CompileError) as caught:
                    compile_source(invalid, experimental_functions=True)
                self.assertIn(expected, str(caught.exception))

    def test_experimental_input_accepts_reserved_fly_alias(self):
        source = "[☕ = 0]\n" + _eat_map("food", "[chirp(food)]→[end]", "[end]")
        alias_source = source.replace("eat 🪰", "eat fly")
        output = io.StringIO()
        execute(
            compile_source(alias_source, experimental_functions=True),
            output,
            input_stream=io.StringIO("fly\n"),
        )
        self.assertEqual(output.getvalue(), "fly\n")

        with self.assertRaises(CompileError):
            compile_source(alias_source)
        with self.assertRaises(CompileError):
            compile_source(alias_source.replace("eat fly", "eat FLY"), experimental_functions=True)
        with self.assertRaisesRegex(CompileError, "input destination is reserved: fly"):
            compile_source(
                "[☕ = 0]\n" + _eat_map("fly", "[end]", "[end]"),
                experimental_functions=True,
            )
        for alias in ("coffee", "cf", "web", "home", "fly"):
            for experimental_functions in (False, True):
                with self.subTest(alias=alias, experimental_functions=experimental_functions):
                    with self.assertRaisesRegex(
                        CompileError, f"reserved variable name: {alias}",
                    ):
                        compile_source(
                            f"[☕ = 0]\n[start]→[{alias} = 1]→[end]",
                            experimental_functions=experimental_functions,
                        )

    def test_experimental_input_right_exit_requires_display_coordinates(self):
        prefix = "[start]→"
        source = (
            "[☕ = 0]\n" + prefix + "[eat 🪰 as food]─[input]→[chirp(food)]→[end]\n"
            + " " * len(prefix) + "│\n" + " " * len(prefix) + "[done]\n"
            + " " * len(prefix) + "↓\n" + " " * len(prefix) + "[end]"
        )
        with self.assertRaisesRegex(CompileError, "Unicode cell alignment"):
            compile_source(source, experimental_functions=True)
        class FixtureWidthData:
            def display_segments(self, text):
                return tuple(
                    (index, index + 1, 2 if character == "🪰" else 1)
                    for index, character in enumerate(text)
                )
            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))
        with patch("drunkspider.load_display_width_data", return_value=FixtureWidthData()):
            program = compile_source(source, experimental_functions=True, coordinate_mode="display")
        output = io.StringIO()
        execute(program, output, input_stream=io.StringIO("fly\n"))
        self.assertEqual(output.getvalue(), "fly\n")

    def test_experimental_input_spidercam_escapes_text_without_changing_program_output(self):
        source = "[☕ = 0]\n" + _eat_map("food", "[chirp(food)]→[end]", "[end]")
        output = io.StringIO()
        observation = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output,
                input_stream=io.StringIO("\x1b[31m\n"), observation=observation)
        self.assertEqual(output.getvalue(), "\x1b[31m\n")
        self.assertNotIn("\x1b", observation.getvalue())
        self.assertIn(r"\u{001B}", observation.getvalue())

    def test_experimental_input_example_works_with_cli_stdin_file_map_and_step(self):
        path = ROOT / "examples" / "input_functions.dso"
        food = ROOT / "examples" / "input_food.txt"
        expected = "first fly\n1\nsecond fly\n1\ndone\n0\n"
        for command in ("check", "map", "run"):
            result = subprocess.run(
                [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                input=food.read_text(encoding="utf-8"), capture_output=True, text=True, check=False, timeout=5,
            )
            with self.subTest(command=command):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, expected)
                elif command == "map":
                    self.assertIn("[eat 🪰 as food]", result.stdout)
                    self.assertRegex(result.stdout, r"next: input: #\d+, done: #\d+")
        for step in (False, True):
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--input-file", str(food)]
                + (["--spidercam-step"] if step else []),
                input="\n" * 80, capture_output=True, text=True, check=False, timeout=5,
            )
            with self.subTest(step=step):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                if step:
                    self.assertIn("finished", result.stderr)
                    self.assertIn("function: read_one", result.stderr)
                    self.assertIn("Enter: next box", result.stderr)
                else:
                    self.assertEqual(result.stderr, "")

    def test_experimental_input_file_and_step_options_are_checked_before_execution(self):
        path = ROOT / "examples" / "input_functions.dso"
        for command, options, message in (
            ("run", ["--spidercam-step", "--experimental-functions"], "requires --input-file"),
            ("check", ["--input-file", "missing", "--experimental-functions"], "only available with run"),
            ("map", ["--input-file", "missing", "--experimental-functions"], "only available with run"),
            ("run", ["--input-file", "missing"], "requires --experimental-functions"),
            ("run", ["--input-file", "one", "--input-file", "two", "--experimental-functions"], "only be specified once"),
        ):
            with self.subTest(options=options):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), *options],
                    input="must not be consumed\n", capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
        controls = io.StringIO("untouched")
        with patch("sys.stdin", controls), patch("sys.stdout", io.StringIO()), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                main(["run", str(path), "--experimental-functions", "--spidercam-step"])
        self.assertEqual(controls.tell(), 0)

    def test_experimental_input_file_io_failures_are_reported(self):
        path = ROOT / "examples" / "input_functions.dso"
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.txt"
            invalid = Path(directory) / "invalid.txt"
            invalid.write_bytes(b"\xff")
            for food, code, message in (
                (missing, 2, "No such file"),
                (invalid, 2, "is not valid UTF-8 at byte 1"),
            ):
                with self.subTest(food=food):
                    result = subprocess.run(
                        [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--input-file", str(food)],
                        capture_output=True, text=True, check=False, timeout=5,
                    )
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(message, result.stderr)
                    if food == invalid:
                        self.assertNotIn("No input value was assigned", result.stderr)
                        self.assertNotIn("line 6", result.stderr)
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("function declarations are not supported", result.stderr)

    def test_experimental_input_text_can_be_returned_and_used_as_a_string_default(self):
        source = (
            "[☕ = 0]\nfunction read_one() returns\n"
            + _eat_map("food", "[return food]", "[return 0]", function=True)
            + "[start]→[answer = read_one()]→[end]"
        )
        source = source.replace("[answer = read_one()]→[end]", '[answer = read_one()]→[chirp(answer)]→[end]')
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("coffee\n"))
        self.assertEqual(output.getvalue(), "coffee\n")
        source = (
            "[☕ = 0]\nfunction f(n = web food) returns\n[function start]→[return n]\n"
            + _eat_map("food", "[answer = f()]→[chirp(answer)]→[end]", "[end]")
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, input_stream=io.StringIO("coffee\n"))
        self.assertEqual(output.getvalue(), "coffee\n")

    def test_experimental_boolean_function_defaults_are_used_and_overridden(self):
        source = (
            "[☕ = 0]\nfunction f(value = true) returns\n"
            "[function start]→[return value]\n"
            "[start]→[answer = f()]→[chirp(answer)]→[answer = f(false)]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\n")

    def test_experimental_defaults_accept_omitted_trailing_arguments_and_overrides(self):
        source = (
            "[☕ = 0]\nfunction add(n, amount = 1) returns\n"
            "[function start]→[return n + amount]\n"
            "[start]→[answer = add(20)]→[chirp(answer)]→[answer = add(20, 22)]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 0)
        self.assertEqual(output.getvalue(), "21\n42\n")

    def test_experimental_string_defaults_resolve_preceding_parameters_and_preserve_commas(self):
        source = (
            '[☕ = 0]\nfunction greet(name, message = "Hello, " + name) returns\n'
            "[function start]→[return message]\n"
            '[start]→[answer = greet("Alice, Bob")]→[chirp(answer)]→'
            '[answer = greet("Bee", "Hi, ")]→[chirp(answer)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "Hello, Alice, Bob\nHi, \n")

    def test_experimental_function_values_support_multiple_addition_terms(self):
        source = (
            '[☕ = 0]\nfunction total(n) returns\n[function start]→[return n + 1 + 1]\n'
            'function greet(name, message = "Hello, " + name + "!") returns\n'
            '[function start]→[return message + " Welcome" + "!"]\n'
            '[start]→[answer = greet("Alice" + ", " + "Bob")]→[chirp(answer)]→'
            '[answer = greet("Bee", "Hi, " + "there" + "!")]→[chirp(answer)]→'
            '[number = total(10 + 20 + 12)]→[chirp(number)]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "Hello, Alice, Bob! Welcome!\nHi, there! Welcome!\n44\n",
        )

    def test_experimental_defaults_resolve_previous_arguments_left_to_right(self):
        source = (
            "[☕ = 0]\nfunction f(a = 1, b = a + 1, c = b + a) returns\n"
            "[function start]→[return c]\n"
            "[start]→[answer = f()]→[chirp(answer)]→[answer = f(10)]→[chirp(answer)]→"
            "[answer = f(10, 20)]→[chirp(answer)]→[answer = f(10, 20, 99)]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "3\n21\n30\n99\n")

    def test_experimental_defaults_read_current_shared_values_only_when_omitted(self):
        source = (
            "[☕ = 0]\nfunction f(n = web count) returns\n[function start]→[return n]\n"
            "function optional(n = missing) returns\n[function start]→[return n]\n"
            "[start]→[web count = 3]→[answer = f()]→[chirp(answer)]→[web count = 8]→"
            "[answer = f()]→[chirp(answer)]→[answer = optional(42)]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "3\n8\n42\n")

    def test_experimental_defaults_distinguish_previous_parameters_and_explicit_shared_values(self):
        source = (
            "[☕ = 0]\nfunction f(a, b = a + web a) returns\n[function start]→[return b]\n"
            "function g(a = web b, b = 1) returns\n[function start]→[return a + b]\n"
            "[start]→[web a = 100]→[web b = 20]→[answer = f(10)]→[chirp(answer)]→"
            "[answer = g()]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "110\n21\n")

    def test_experimental_defaults_cannot_read_caller_or_callee_locals(self):
        source = (
            "[☕ = 0]\nfunction outer(x) returns\n"
            "[function start]→[local y = 88]→[answer = inner()]→[return answer + x]\n"
            "function inner(n = x + y) returns\n"
            "[function start]→[local x = 77]→[local y = 66]→[return n]\n"
            "[start]→[web x = 5]→[web y = 6]→[local x = 100]→"
            "[result = outer(99)]→[chirp(result)]→[chirp(x)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "110\n100\n")
        source = (
            "[☕ = 0]\nfunction inner(n = missing) returns\n[function start]→[return n]\n"
            "[start]→[local missing = 99]→[answer = inner()]→[end]"
        )
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_defaults_validate_all_declarations_even_when_not_called(self):
        for parameters, message in (
            ("a = 1, b", "default parameters must follow required parameters"),
            ("a = a", "current or later parameter"),
            ("a = b, b = 1", "current or later parameter"),
            ("a = b + 1, b = 2", "current or later parameter"),
            ('a = "text" + b, b = 2', "current or later parameter"),
            ("a = 1, a = 2", "duplicate function parameter"),
            ("local = 1", "invalid or reserved"),
            ("a =", "invalid or reserved"),
            ("a = 1,", "invalid or reserved"),
            ("a = other()", "undefined function: other"),
            (r'a = "\q"', "unsupported escape"),
            ("a = 1 + + 2", "invalid or reserved"),
            ("a = " + "1" * 35, "34 significant digits"),
        ):
            with self.subTest(parameters=parameters):
                source = (
                    f"[☕ = 0]\nfunction unused({parameters}) returns\n"
                    "[function start]→[return 1]\n[start]→[end]"
                )
                with self.assertRaises(CompileError) as caught:
                    compile_source(source, experimental_functions=True)
                self.assertIn(message, str(caught.exception))
                self.assertEqual(caught.exception.diagnostics[0].row, 2)

    def test_experimental_defaults_validate_argument_range_in_unreachable_calls(self):
        for call, received in (("f()", 0), ("f(1, 2, 3)", 3)):
            with self.subTest(call=call):
                source = (
                    "[☕ = 0]\nfunction f(a, b = 1) returns\n[function start]→[return a + b]\n"
                    f"[start]→[end]\n[{call}]→[end]"
                )
                with self.assertRaises(CompileError) as caught:
                    compile_source(source, experimental_functions=True)
                self.assertIn(f"expects 1 to 2 arguments; got {received}", str(caught.exception))
                self.assertEqual(caught.exception.diagnostics[0].row, 5)

    def test_experimental_default_failure_points_to_declaration_and_stops_before_body(self):
        declaration = "  function f(n = web missing) returns"
        source = (
            "[☕ = 0]\n" + declaration + '\n[function start]→[chirp("body")]→[return n]\n'
            '[start]→[answer = f()]→[chirp("after")]→[end]'
        )
        output = io.StringIO()
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing") as caught:
            execute(compile_source(source, experimental_functions=True), output, observation=observation)
        diagnostic = caught.exception.diagnostic
        self.assertEqual((diagnostic.row, diagnostic.offset), (2, declaration.index("web missing") + 1))
        self.assertIn("default value of parameter n", diagnostic.hint)
        self.assertEqual(output.getvalue(), "")
        self.assertNotIn('function: [raw] "f"', observation.getvalue())
        self.assertNotIn("finished", observation.getvalue())

    def test_experimental_default_shared_references_collect_names_in_unused_functions(self):
        source = (
            "[☕ = 0]\nfunction set_count()\n[function start]→[count = 7]→[return]\n"
            "function unused(n = web count) returns\n[function start]→[return n]\n"
            "[start]→[set_count()]→[chirp(count)]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertFalse(program.functions[0].execution_map.local_names)
        execute(program, output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_defaults_work_with_void_functions_and_large_literals(self):
        value = "9" * 34
        source = (
            f"[☕ = 0]\nfunction f(n = {value})\n[function start]→[chirp(n)]→[end]\n"
            "[start]→[f()]→[f(2)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), value + "\n2\n")

    def test_experimental_recursive_defaults_are_evaluated_per_call_and_restored(self):
        prefix = "[function start]→"
        source = (
            "[☕ = 0]\nfunction f(n = 0, tally = n + 1) returns\n"
            f"{prefix}[if(n < 2)]─[true]→[answer = f(n + 1)]→[return tally + answer]\n"
            + " " * len(prefix) + "│\n"
            + " " * len(prefix) + "[false]\n"
            + " " * len(prefix) + "↓\n"
            + " " * len(prefix) + "[return tally]\n"
            "[start]→[result = f()]→[chirp(result)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "6\n")

    def test_experimental_defaults_are_ready_at_function_entry_without_extra_step_prompts(self):
        source = (
            "[☕ = 0]\nfunction f(n = 7) returns\n[function start]→[return n]\n"
            "[start]→[answer = f()]→[chirp(answer)]→[end]"
        )
        output = io.StringIO()
        observation = io.StringIO()
        controls = io.StringIO("\n" * 5)
        execute(compile_source(source, experimental_functions=True), output,
                observation=observation, step_input=controls)
        self.assertEqual(output.getvalue(), "7\n")
        self.assertEqual(controls.tell(), 5)
        self.assertEqual(observation.getvalue().count("Enter: next box"), 5)
        function_entry = next(
            frame for frame in observation.getvalue().split("[SpiderCam step=")
            if 'function: [raw] "f"' in frame
        )
        self.assertIn('[raw] "n"=[raw] "7"', function_entry)
        self.assertEqual(observation.getvalue().count(" finished "), 1)

    def test_experimental_default_example_works_with_cli_check_map_and_run(self):
        path = ROOT / "examples" / "default_functions.dso"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, "21\n42\n21\n41\n")
                elif command == "map":
                    self.assertIn("function add(n, amount = 1) returns", result.stdout)
                    self.assertIn("Function pair", result.stdout)
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("function declarations are not supported", result.stderr)

    def test_experimental_automatic_locals_are_independent_and_restore_nested_callers(self):
        source = (
            "[☕ = 0]\nfunction outer(n) returns\n"
            "[function start]→[temp = n]→[answer = inner(n + 1)]→[return temp + answer]\n"
            "function inner(n) returns\n[function start]→[temp = n + n]→[return temp]\n"
            "[start]→[local temp = 100]→[result = outer(10)]→[chirp(result)]→"
            "[result = outer(1)]→[chirp(result)]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp", "answer"})
        self.assertEqual(program.functions[1].execution_map.local_names, {"temp"})
        output = io.StringIO()
        execute(program, output)
        self.assertEqual(output.getvalue(), "32\n5\n100\n")

    def test_experimental_automatic_local_values_do_not_leak_into_main(self):
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[temp = 7]→[return]\n"
            "[start]→[f()]→[chirp(temp)]→[end]"
        )
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(compile_source(source, experimental_functions=True), io.StringIO(), observation=observation)
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertNotIn('[raw] "temp"=', final_frame)

    def test_experimental_automatic_local_reads_before_assignment_fail_without_shared_fallback(self):
        for assignment in ("[temp = 7]", "[temp = identity(7)]"):
            source = (
                "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                f"function f()\n[function start]→[chirp(temp)]→{assignment}→[return]\n"
                "[start]→[local temp = 100]→[f()]→[end]"
            )
            output = io.StringIO()
            with self.subTest(assignment=assignment):
                with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp") as caught:
                    execute(compile_source(source, experimental_functions=True), output)
                self.assertIn("Local variable temp has not been initialized", caught.exception.diagnostic.hint)
                self.assertEqual(caught.exception.diagnostic.row, 5)
                self.assertEqual(output.getvalue(), "")
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[temp = temp + 1]→[return]\n"
            "[start]→[f()]→[end]"
        )
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(compile_source(source, experimental_functions=True), io.StringIO())

    def test_experimental_automatic_local_names_include_unreachable_assignments(self):
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[chirp(temp)]→[return]\n"
            "[temp = 7]→[end]\n[start]→[f()]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertTrue(program.warnings)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp"})
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(program, io.StringIO())

    def test_experimental_main_assignments_collect_shared_names_before_execution(self):
        for assignment in ("[count = 7]", "[count = identity(7)]"):
            source = (
                "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                "function f()\n[function start]→[count = 3]→[return]\n"
                f"[start]→[f()]→[chirp(count)]→{assignment}→[end]"
            )
            output = io.StringIO()
            with self.subTest(assignment=assignment):
                program = compile_source(source, experimental_functions=True)
                self.assertFalse(program.functions[1].execution_map.local_names)
                execute(program, output)
                self.assertEqual(output.getvalue(), "3\n")
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[count = 3]→[return]\n"
            "[start]→[f()]→[chirp(count)]→[end]\n[count = 7]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertTrue(program.warnings)
        execute(program, output)
        self.assertEqual(output.getvalue(), "3\n")

    def test_experimental_shared_references_and_targets_in_unused_functions_collect_names(self):
        for body in (
            "[web count = 99]", "[🕸 count = 99]", "[web count = identity(99)]",
            "[chirp(web count)]", "[copy = web count + 1]", "[identity(web count)]",
        ):
            source = (
                "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                "function f()\n[function start]→[count = 3]→[return]\n"
                f"function unused()\n[function start]→{body}→[return]\n"
                "[start]→[f()]→[chirp(count)]→[end]"
            )
            with self.subTest(body=body):
                output = io.StringIO()
                program = compile_source(source, experimental_functions=True)
                self.assertFalse(program.functions[1].execution_map.local_names)
                execute(program, output)
                self.assertEqual(output.getvalue(), "3\n")
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[count = 3]→[return]\n"
            "function unused() returns\n[function start]→[return web count]\n"
            "[start]→[f()]→[chirp(count)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "3\n")

    def test_experimental_comments_strings_and_similar_identifiers_do_not_collect_shared_names(self):
        source = (
            "[☕ = 0]\n// web temp\nfunction f()\n"
            '[function start]→[temp = 3]→[chirp("web temp")]→[return]\n'
            "function unused(myweb, temp)\n[function start]→[copy = myweb + temp]→[return]\n"
            "[start]→[f()]→[chirp(temp)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp"})
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(program, output)
        self.assertEqual(output.getvalue(), "web temp\n")

    def test_experimental_parameters_and_explicit_locals_take_priority_over_shared_names(self):
        source = (
            "[☕ = 0]\nfunction f(count) returns\n"
            "[function start]→[count = count + 1]→[local temp = 2]→[temp = temp + 1]→[return count + temp]\n"
            "[start]→[web count = 100]→[web temp = 200]→[answer = f(10)]→"
            "[chirp(answer)]→[chirp(count)]→[chirp(temp)]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(program.functions[0].execution_map.local_names, {"temp"})
        execute(program, output)
        self.assertEqual(output.getvalue(), "14\n100\n200\n")

    def test_experimental_automatic_local_values_are_uninitialized_on_each_call(self):
        prefix = "[function start]→"
        source = (
            "[☕ = 0]\nfunction f(n) returns\n"
            f"{prefix}[if(n == 1)]─[true]→[temp = 7]→[return temp]\n"
            + " " * len(prefix) + "│\n"
            + " " * len(prefix) + "[false]\n"
            + " " * len(prefix) + "↓\n"
            + " " * len(prefix) + "[return temp]\n"
            "[start]→[answer = f(1)]→[chirp(answer)]→[answer = f(0)]→[end]"
        )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: temp"):
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "7\n")

    def test_experimental_recursive_calls_restore_automatic_local_values(self):
        prefix = "[function start]→[temp = n]→"
        source = (
            "[☕ = 0]\nfunction f(n) returns\n"
            f"{prefix}[if(n < 2)]─[true]→[answer = f(n + 1)]→[return temp + answer]\n"
            + " " * len(prefix) + "│\n"
            + " " * len(prefix) + "[false]\n"
            + " " * len(prefix) + "↓\n"
            + " " * len(prefix) + "[return temp]\n"
            "[start]→[result = f(0)]→[chirp(result)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "3\n")

    def test_experimental_unreachable_shared_references_collect_names(self):
        source = (
            "[☕ = 0]\nfunction f()\n[function start]→[count = 3]→[return]\n"
            "[chirp(web count)]→[end]\n[start]→[f()]→[chirp(count)]→[end]"
        )
        output = io.StringIO()
        program = compile_source(source, experimental_functions=True)
        self.assertTrue(program.warnings)
        self.assertFalse(program.functions[0].execution_map.local_names)
        execute(program, output)
        self.assertEqual(output.getvalue(), "3\n")

    def test_experimental_shared_names_in_both_comparison_operands_are_collected(self):
        for kind in ("if", "while"):
            for condition in ("web count < 9", "9 < web count"):
                prefix = "[function start]→"
                source = (
                    "[☕ = 0]\nfunction f()\n[function start]→[count = 3]→[return]\n"
                    f"function unused()\n{prefix}[{kind}({condition})]─[true]→[return]\n"
                    + " " * len(prefix) + "│\n"
                    + " " * len(prefix) + "[false]\n"
                    + " " * len(prefix) + "↓\n"
                    + " " * len(prefix) + "[return]\n"
                    "[start]→[f()]→[chirp(count)]→[end]"
                )
                with self.subTest(kind=kind, condition=condition):
                    output = io.StringIO()
                    program = compile_source(source, experimental_functions=True)
                    self.assertFalse(program.functions[0].execution_map.local_names)
                    execute(program, output)
                    self.assertEqual(output.getvalue(), "3\n")

    def test_experimental_automatic_local_example_works_with_cli_and_spidercam(self):
        path = ROOT / "examples" / "automatic_local_functions.dso"
        for command in ("check", "map", "run"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, "32\n5\n100\n")
                elif command == "map":
                    self.assertIn("[temp = n]", result.stdout)
                    self.assertIn("[answer = inner(n + 1)]", result.stdout)
                    self.assertIn("Function inner", result.stdout)
        observation = io.StringIO()
        execute(compile_source(path.read_text(encoding="utf-8"), experimental_functions=True),
                io.StringIO(), observation=observation)
        frames = observation.getvalue().split("[SpiderCam step=")[1:]
        inner_frames = [frame for frame in frames if 'function: [raw] "inner"' in frame]
        self.assertNotIn('[raw] "temp"=', inner_frames[0])
        self.assertTrue(any('[raw] "temp"=[raw] "22"' in frame for frame in inner_frames))
        self.assertIn('[raw] "temp"=[raw] "100"', frames[-1])
        self.assertNotIn('[raw] "answer"=', frames[-1])
        result = subprocess.run(
            [sys.executable, str(CLI), "run", str(path)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("function declarations are not supported", result.stderr)

    def test_experimental_locals_are_independent_in_main_and_each_function_call(self):
        source = (
            "[☕ = 0]\nfunction next_value(n) returns\n"
            "[function start]→[local temp = n + 1]→[return temp]\n"
            "[start]→[web temp = 100]→[local answer = next_value(1)]→[chirp(answer)]→"
            "[answer = next_value(10)]→[chirp(answer)]→[chirp(web temp)]→[end]"
        )
        output = io.StringIO()
        observation = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, observation=observation)
        self.assertEqual(output.getvalue(), "2\n11\n100\n")
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('[raw] "answer"=[raw] "11"', final_frame)
        self.assertIn('[raw] "temp"=[raw] "100"', final_frame)

    def test_experimental_local_scope_shadows_shared_even_before_initialization(self):
        for declaration in ("[local x = 99]", "[local x = identity(99)]"):
            source = (
                "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
                f"[start]→[web x = 10]→[chirp(x)]→{declaration}→[end]"
            )
            output = io.StringIO()
            observation = io.StringIO()
            with self.subTest(declaration=declaration):
                with self.assertRaisesRegex(RuntimeError_, "undefined variable: x") as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertIn("Local variable x has not been initialized", caught.exception.diagnostic.hint)
                self.assertEqual(output.getvalue(), "")
                final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
                self.assertNotIn('[raw] "x"=', final_frame)

    def test_experimental_local_declaration_can_initialize_from_shared_or_prior_local(self):
        for preparation, expected in (("", "11\n10\n"), ("[x = 3]→", "4\n10\n")):
            source = (
                "[☕ = 0]\n[start]→[web x = 10]→" + preparation
                + "[local x = x + 1]→[chirp(x)]→[chirp(web x)]→[end]"
            )
            output = io.StringIO()
            with self.subTest(preparation=preparation):
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), expected)
        source = (
            "[☕ = 0]\nfunction identity(n) returns\n[function start]→[return n]\n"
            "[start]→[web x = 10]→[local x = identity(x + 1)]→[chirp(x)]→[chirp(web x)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "11\n10\n")

    def test_experimental_local_initialization_error_reports_initializer_context(self):
        source = (
            "[☕ = 0]\n[start]→[x = 3]→[local x = x + missing]→[end]"
        )
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: missing") as caught:
            execute(compile_source(source, experimental_functions=True), io.StringIO(), observation=observation)
        self.assertIn("evaluating the initial value of local x", caught.exception.diagnostic.hint)
        self.assertIn('[raw] "x"=[raw] "3"', observation.getvalue())
        self.assertNotIn("finished", observation.getvalue())
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: x") as caught:
            execute(
                compile_source("[☕ = 0]\n[start]→[local x = x + 1]→[end]", experimental_functions=True),
                io.StringIO(),
            )
        self.assertIn("initial value of local x", caught.exception.diagnostic.hint)

    def test_experimental_local_names_are_checked_even_in_unreachable_boxes(self):
        for source, expected in (
            ("[☕ = 0]\n[start]→[local x = 1]→[end]\n[local x = 2]→[end]", "duplicate local declaration"),
            ("[☕ = 0]\nfunction f(x)\n[function start]→[local x = 1]→[return]\n[start]→[f(1)]→[end]", "conflicts with a parameter"),
            ("[☕ = 0]\n[start]→[local chirp = 1]→[end]", "reserved name"),
            ("[☕ = 0]\n[start]→[local x]→[end]", "unsupported or invalid"),
        ):
            with self.subTest(source=source):
                with self.assertRaises(CompileError) as caught:
                    compile_source(source, experimental_functions=True)
                self.assertIn(expected, str(caught.exception))

    def test_experimental_nested_calls_restore_the_callers_local_values(self):
        source = (
            "[☕ = 0]\nfunction outer(n) returns\n"
            "[function start]→[local temp = n]→[local answer = inner(n + 1)]→[return temp + answer]\n"
            "function inner(n) returns\n[function start]→[local temp = n + n]→[return temp]\n"
            "[start]→[local temp = 100]→[local result = outer(10)]→[chirp(result)]→[chirp(temp)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "32\n100\n")

    def test_experimental_explicit_shared_assignment_bypasses_local_shadow(self):
        source = (
            "[☕ = 0]\n[start]→[web x = 10]→[local x = 99]→[web x = x + 1]→"
            "[chirp(x)]→[chirp(web x)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "99\n11\n")

    def test_experimental_local_declaration_remains_opt_in(self):
        source = "[☕ = 0]\n[start]→[local x = 1]→[chirp(x)]→[end]"
        with self.assertRaises(CompileError):
            compile_source(source)
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_local_initializer_reuses_previous_local_value_on_loop_reentry(self):
        source = LOOP.read_text(encoding="utf-8").replace("[☕ = 10]", "[☕ = 3]")
        for original, replacement in (
            ("[web count = 0]", "[web x = 10]"),
            ("[while (count < 3)]", "[while(true)]"),
            ("[chirp(count)]", "[chirp(web x)]"),
            ("[count = count + 1]", "[local x = x + 1]"),
        ):
            source = source.replace(
                original, replacement[:-1] + " " * (len(original) - len(replacement)) + "]",
            )
        output = io.StringIO()
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted"):
            execute(compile_source(source, experimental_functions=True), output, observation=observation)
        self.assertEqual(output.getvalue(), "10\n10\n10\n")
        final_frame = observation.getvalue().rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('[raw] "x"=[raw] "13"', final_frame)
        self.assertNotIn("finished", observation.getvalue())

    def test_experimental_unreachable_local_declaration_still_shadows_shared_value(self):
        source = (
            "[☕ = 0]\nfunction read()\n[function start]→[chirp(x)]→[return]\n"
            "[local x = 99]→[end]\n[start]→[web x = 10]→[read()]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertTrue(program.warnings)
        with self.assertRaisesRegex(RuntimeError_, "undefined variable: x") as caught:
            execute(program, io.StringIO())
        self.assertIn("declaration shadows the shared variable", caught.exception.diagnostic.hint)

    def test_experimental_local_example_works_with_cli_check_map_and_run(self):
        path = ROOT / "examples" / "local_functions.dso"
        for command in ("check", "map", "run"):
            result = subprocess.run(
                [sys.executable, str(CLI), command, str(path), "--experimental-functions", "--strict-unreachable"],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            if command == "run":
                self.assertEqual(result.stdout, "2\n11\n100\n")
            elif command == "map":
                self.assertIn("[local answer = next_value(1)]", result.stdout)
                self.assertIn("[local temp = n + 1]", result.stdout)

    def test_experimental_explicit_shared_reads_work_in_all_numeric_expression_positions(self):
        source = (
            "[☕ = 0]\nfunction inspect(count) returns\n"
            "[function start]→[chirp(count)]→[chirp(web   count)]→"
            "[web copy = web count + count]→[return web count + copy]\n"
            "[start]→[web count = 10]→[web answer = inspect(web count + 10)]→"
            "[chirp(answer)]→[chirp(web count)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "20\n10\n40\n10\n")

    def test_experimental_explicit_shared_reads_in_if_and_while_conditions(self):
        prefix = "[function start]→"
        for kind in ("if", "while"):
            for parameter, expected, caffeine in ((20, "10\n", 4 if kind == "while" else 5), (5, "5\n", 5)):
                with self.subTest(kind=kind, parameter=parameter):
                    source = (
                        f"[☕ = 5]\nfunction choose(count) returns\n"
                        f"{prefix}[{kind}(web count < count)]─[true]→[return web count]\n"
                        + " " * len(prefix) + "│\n"
                        + " " * len(prefix) + "[false]\n"
                        + " " * len(prefix) + "↓\n"
                        + " " * len(prefix) + "[return count]\n"
                        f"[start]→[web count = 10]→[web answer = choose({parameter})]→[chirp(answer)]→[end]"
                    )
                    output = io.StringIO()
                    self.assertEqual(execute(compile_source(source, experimental_functions=True), output), caffeine)
                    self.assertEqual(output.getvalue(), expected)

    def test_experimental_shared_assignment_rhs_uses_shared_target_but_other_parameters(self):
        for marker in ("web", "🕸"):
            source = (
                "[☕ = 0]\nfunction update(count, amount) returns\n"
                f"[function start]→[{marker} count = count + amount]→[return count]\n"
                "function identity(value) returns\n[function start]→[return value]\n"
                "function via_call(count) returns\n"
                f"[function start]→[{marker} count = identity(count + 1)]→[return web count]\n"
                "[start]→[web count = 10]→[web answer = update(20, 3)]→[chirp(answer)]→"
                "[chirp(web count)]→[web answer = via_call(99)]→[chirp(answer)]→[end]"
            )
            output = io.StringIO()
            with self.subTest(marker=marker):
                execute(compile_source(source, experimental_functions=True), output)
                self.assertEqual(output.getvalue(), "20\n13\n14\n")

    def test_experimental_missing_shared_variable_does_not_fall_back_to_parameter(self):
        for body in ("[chirp(web count)]→[return]", "[web count = count + 1]→[return]"):
            source = (
                f"[☕ = 0]\nfunction read(count)\n[function start]→{body}\n"
                '[start]→[read(7)]→[chirp("after")]→[end]'
            )
            output = io.StringIO()
            observation = io.StringIO()
            with self.subTest(body=body):
                with self.assertRaisesRegex(RuntimeError_, "undefined variable: count") as caught:
                    execute(compile_source(source, experimental_functions=True), output, observation=observation)
                self.assertEqual(caught.exception.diagnostic.row, 3)
                self.assertIn("requires an initialized shared variable", caught.exception.diagnostic.hint)
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("finished", observation.getvalue())

    def test_explicit_shared_reads_remain_opt_in_and_reject_malformed_references(self):
        for body in ("[chirp(web count)]", "[web value = web count + 1]"):
            source = f"[☕ = 0]\n[start]→[web count = 10]→{body}→[end]"
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    compile_source(source)
                compile_source(source, experimental_functions=True)
        for reference in ("web 1", "web count extra", "web web count"):
            source = f"[☕ = 0]\n[start]→[chirp({reference})]→[end]"
            with self.subTest(reference=reference):
                with self.assertRaises(CompileError):
                    compile_source(source, experimental_functions=True)

    def test_experimental_explicit_shared_read_cli_reports_missing_shared_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.dso"
            source = (
                "[☕ = 0]\nfunction read(count) returns\n"
                "[function start]→[return web count]\n"
                "[start]→[web answer = read(7)]→[chirp(answer)]→[end]"
            )
            path.write_text(source, encoding="utf-8")
            for flags in ([], ["--no-source-context"]):
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(path), "--experimental-functions", *flags],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(":3:18: error:", result.stderr)
                self.assertIn("requires an initialized shared variable", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                if flags:
                    self.assertNotIn(" | ", result.stderr)
                else:
                    self.assertIn(">>[<<return web count]", result.stderr)
            path.write_text(source.replace("[web answer = read(7)]", "[web count = 10]→[web answer = read(7)]"), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--experimental-functions"],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "10\n")

    def test_experimental_functions_accept_string_arguments_and_returns(self):
        path = ROOT / "examples" / "string_function_values.dso"
        source = path.read_text(encoding="utf-8")
        program = compile_source(source, experimental_functions=True)
        output = io.StringIO()
        self.assertEqual(execute(program, output), 0)
        self.assertEqual(output.getvalue(), "Hello, Alice, Bob! Welcome!\n")

    def test_experimental_boolean_function_example_runs(self):
        path = ROOT / "examples" / "boolean_function_values.dso"
        program = compile_source(path.read_text(encoding="utf-8"), experimental_functions=True)
        output = io.StringIO()
        self.assertEqual(execute(program, output), 0)
        self.assertEqual(output.getvalue(), "false\ntrue\nfalse\n")

    def test_experimental_functions_accept_boolean_arguments_and_returns(self):
        source = (
            "[☕ = 0]\nfunction echo(value) returns\n"
            "[function start]→[return value]\n"
            "function flag() returns\n"
            "[function start]→[return true]\n"
            '[start]→[web result = echo(false)]→[chirp(result)]→'
            "[result = (flag())]→[chirp(result)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\ntrue\n")

    def test_experimental_functions_can_chirp_return_values_directly(self):
        source = (
            '[☕ = 0]\nfunction greet(name) returns\n'
            '[function start]→[return "Hello, " + name]\n'
            "function relay(name) returns\n"
            "[function start]→[answer = greet(name)]→[return answer]\n"
            'function enabled() returns\n[function start]→[return true]\n'
            'function add(n) returns\n[function start]→[return n + 1 + 1]\n'
            '[start]→[chirp(relay("Alice"))]→[chirp(greet("Bob"))]→[chirp((enabled()))]→'
            '[chirp(add(40))]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "Hello, Alice\nHello, Bob\ntrue\n42\n")

        void_source = (
            "[☕ = 0]\nfunction notify()\n[function start]→[return]\n"
            "[start]→[chirp(notify())]→[end]"
        )
        with self.assertRaisesRegex(CompileError, "does not return a value"):
            compile_source(void_source, experimental_functions=True)

        with self.assertRaisesRegex(CompileError, "undefined function: absent"):
            compile_source("[☕ = 0]\n[start]→[chirp(absent())]→[end]", experimental_functions=True)
        with self.assertRaisesRegex(
            RuntimeError_, "addition requires numeric values or two strings",
        ):
            execute(
                compile_source(
                    "[☕ = 0]\nfunction identity(value) returns\n"
                    "[function start]→[return value]\n"
                    "[start]→[chirp(identity(true) + 1)]→[end]",
                    experimental_functions=True,
                ),
                io.StringIO(),
            )

    def test_experimental_boolean_function_calls_can_drive_if_and_while(self):
        prefix = (
            "[☕ = 0]\nfunction ready(value) returns\n"
            "[function start]→[return value]\n"
        )
        for enabled, expected in ((True, "yes\n"), (False, "no\n")):
            main_prefix = f"[start]→[web enabled = {'true' if enabled else 'false'}]→"
            condition = "[if((ready(web enabled)))]"
            branch = prefix + main_prefix + f'{condition}─[true]→[chirp("yes")]→[end]\n'
            column = len(main_prefix)
            branch += " " * column + "│\n" + " " * column + "[false]\n"
            branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
            output = io.StringIO()
            execute(compile_source(branch, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), expected)

        prefix = (
            "[☕ = 1]\nfunction should_continue(value) returns\n"
            "[function start]→[return value]\n"
        )
        for running, expected, remaining in (
            (True, "tick\n", 0), (False, "stop\n", 1),
        ):
            main_prefix = f"[start]→[web running = {'true' if running else 'false'}]→"
            condition = "[while(should_continue(web running))]"
            branch = prefix + main_prefix + f'{condition}─[true]→[chirp("tick")]→[end]\n'
            column = len(main_prefix)
            branch += " " * column + "│\n" + " " * column + "[false]\n"
            branch += " " * column + "↓\n" + " " * column + '[chirp("stop")]→[end]'
            output = io.StringIO()
            remaining_caffeine = execute(
                compile_source(branch, experimental_functions=True), output,
            )
            self.assertEqual(output.getvalue(), expected)
            self.assertEqual(remaining_caffeine, remaining)

        prefix = (
            "[☕ = 0]\nfunction numeric() returns\n"
            "[function start]→[return 1]\n"
        )
        main_prefix = "[start]→"
        branch = prefix + f'{main_prefix}[if(numeric())]─[true]→[chirp("yes")]→[end]\n'
        column = len(main_prefix)
        branch += " " * column + "│\n" + " " * column + "[false]\n"
        branch += " " * column + "↓\n" + " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

        negated_branch = branch.replace("[if(numeric())]", "[if(!numeric())]")
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source(negated_branch, experimental_functions=True), io.StringIO())

        void_source = negated_branch.replace("function numeric() returns", "function numeric()").replace(
            "[return 1]", "[return]",
        )
        with self.assertRaisesRegex(CompileError, "does not return a value"):
            compile_source(void_source, experimental_functions=True)

    def test_experimental_negated_boolean_function_calls_can_drive_if(self):
        prefix = (
            "[☕ = 0]\nfunction ready(value) returns\n"
            "[function start]→[return value]\n"
        )
        for ready, expected in ((True, "no\n"), (False, "yes\n")):
            condition = f"[if(!ready({'true' if ready else 'false'}))]"
            branch = prefix + "[start]→" + condition + '─[true]→[chirp("yes")]→[end]\n'
            branch += " " * len("[start]→") + "│\n"
            branch += " " * len("[start]→") + "[false]\n"
            branch += " " * len("[start]→") + "↓\n"
            branch += " " * len("[start]→") + '[chirp("no")]→[end]'
            output = io.StringIO()
            execute(compile_source(branch, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), expected)

        prefix = prefix.replace("[☕ = 0]", "[☕ = 1]")
        for ready, expected, remaining in (
            (False, "tick\n", 0), (True, "stop\n", 1),
        ):
            condition = f"[while(!ready({'true' if ready else 'false'}))]"
            branch = prefix + "[start]→" + condition + '─[true]→[chirp("tick")]→[end]\n'
            branch += " " * len("[start]→") + "│\n"
            branch += " " * len("[start]→") + "[false]\n"
            branch += " " * len("[start]→") + "↓\n"
            branch += " " * len("[start]→") + '[chirp("stop")]→[end]'
            output = io.StringIO()
            remaining_caffeine = execute(
                compile_source(branch, experimental_functions=True), output,
            )
            self.assertEqual(output.getvalue(), expected)
            self.assertEqual(remaining_caffeine, remaining)

    def test_experimental_function_calls_can_be_compared_in_conditions(self):
        prefix = (
            "[☕ = 0]\nfunction score() returns\n"
            "[function start]→[return 4]\n"
        )
        for condition, expected in (
            ("[if((score()) > 3)]", "yes\n"),
            ("[if(3 < (score()))]", "yes\n"),
            ("[if((score() > 3))]", "yes\n"),
            ("[if(score() == 5)]", "no\n"),
        ):
            branch = prefix + "[start]→" + condition + '─[true]→[chirp("yes")]→[end]\n'
            column = len("[start]→")
            branch += " " * column + "│\n"
            branch += " " * column + "[false]\n"
            branch += " " * column + "↓\n"
            branch += " " * column + '[chirp("no")]→[end]'
            output = io.StringIO()
            execute(compile_source(branch, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), expected)

        chained_branch = branch.replace("[if(score() == 5)]", "[if(score() < 5 < 10)]")
        output = io.StringIO()
        execute(compile_source(chained_branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")
        negated_chained_branch = branch.replace(
            "[if(score() == 5)]", "[if(!(score() < 5 < 10))]",
        )
        output = io.StringIO()
        execute(compile_source(negated_chained_branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "no\n")

        mutation_prefix = (
            "[☕ = 0]\nfunction change() returns\n"
            "[function start]→[web flag = 2]→[return 1]\n"
        )
        main_prefix = "[start]→[web flag = 1]→"
        column = len(main_prefix)
        mutation_source = (
            mutation_prefix + main_prefix
            + '[if(web flag == change())]─[true]→[chirp("same")]→[end]\n'
            + " " * column + "│\n"
            + " " * column + "[false]\n"
            + " " * column + "↓\n"
            + " " * column + '[chirp("different")]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(mutation_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "same\n")

        invalid_prefix = (
            '[☕ = 0]\nfunction label() returns\n'
            '[function start]→[return "coffee"]\n'
        )
        invalid_condition = "[if(label() > 0)]"
        invalid_source = (
            invalid_prefix + "[start]→" + invalid_condition + '─[true]→[chirp("yes")]→[end]\n'
            + " " * len("[start]→") + "│\n"
            + " " * len("[start]→") + "[false]\n"
            + " " * len("[start]→") + "↓\n"
            + " " * len("[start]→") + '[chirp("no")]→[end]'
        )
        with self.assertRaisesRegex(
            RuntimeError_, "condition requires a numeric value or two strings",
        ):
            execute(compile_source(invalid_source, experimental_functions=True), io.StringIO())

    def test_experimental_two_function_calls_in_comparisons_keep_call_order(self):
        source = (
            "[☕ = 0]\nfunction bump() returns\n"
            "[function start]→[web count = web count + 1]→[return web count]\n"
            "function in_order() returns\n"
            "[function start]→[return bump() < bump()]\n"
            "[start]→[web count = 0]→[matched = bump() < bump()]→[chirp(matched)]→"
            "[chirp(web count)]→[chirp(in_order())]→[chirp(bump() < bump())]→"
            "[chirp(web count)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n2\ntrue\ntrue\n6\n")

    def test_experimental_chirp_can_output_negated_boolean_function_calls(self):
        source = (
            "[☕ = 0]\nfunction echo(value) returns\n"
            "[function start]→[return value]\n"
            "[start]→[chirp(!echo(true))]→[chirp(!echo(false))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\ntrue\n")

        invalid_source = (
            "[☕ = 0]\nfunction numeric() returns\n"
            "[function start]→[return 1]\n"
            "[start]→[chirp(!numeric())]→[end]"
        )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "logical not requires a boolean value"):
            execute(compile_source(invalid_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_negated_boolean_function_calls_can_be_assigned(self):
        source = (
            "[☕ = 0]\nfunction echo(value) returns\n"
            "[function start]→[return value]\n"
            "[start]→[local inverted = (!echo(true))]→[chirp(inverted)]→"
            "[web negated_shared = !echo(false)]→[chirp(negated_shared)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\ntrue\n")

        invalid_source = (
            "[☕ = 0]\nfunction numeric() returns\n"
            "[function start]→[return 1]\n"
            "[start]→[local inverted = false]→[inverted = !numeric()]→"
            '[chirp("not reached")]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "logical not requires a boolean value"):
            execute(compile_source(invalid_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_functions_can_return_comparison_results(self):
        source = (
            "[☕ = 0]\n"
            "function is_above(value, limit) returns\n"
            "[function start]→[return value > limit]\n"
            "function is_not_above(value, limit) returns\n"
            "[function start]→[return !(value > limit)]\n"
            "function is_parenthesized_above(value, limit) returns\n"
            "[function start]→[return ((value > limit))]\n"
            "function is_not_parenthesized_above(value, limit) returns\n"
            "[function start]→[return !((value > limit))]\n"
            "[start]→[chirp(is_above(4, 3))]→[chirp(is_above(2, 3))]→"
            "[chirp(is_not_above(2, 3))]→[chirp(is_parenthesized_above(4, 3))]→"
            "[chirp(is_not_parenthesized_above(2, 3))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\nfalse\ntrue\ntrue\ntrue\n")

    def test_experimental_function_comparisons_can_be_assigned(self):
        prefix = (
            "[☕ = 0]\nfunction score() returns\n"
            "[function start]→[return 4]\n"
        )
        for expression, expected in (
            ("(score()) > 3", "true\n"),
            ("3 < (score())", "true\n"),
            ("((score() > 3))", "true\n"),
            ("!((score() > 3))", "false\n"),
            ("score() == 5", "false\n"),
            ("score() < 5 < 10", "true\n"),
            ("1 < score() < 10", "true\n"),
        ):
            source = prefix + f"[start]→[local matched = {expression}]→[chirp(matched)]→[end]"
            output = io.StringIO()
            execute(compile_source(source, experimental_functions=True), output)
            self.assertEqual(output.getvalue(), expected)

        mutation_source = (
            "[☕ = 0]\nfunction change() returns\n"
            "[function start]→[web flag = 2]→[return 1]\n"
            "[start]→[web flag = 1]→[local matched = web flag == change()]→"
            "[chirp(matched)]→[chirp(web flag)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(mutation_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n2\n")

        for expression, message in (
            ("score(1) > 3", "expects 0 arguments; got 1"),
            ("missing() > 0", "undefined function: missing"),
            ("score() < missing() < 5", "undefined function: missing"),
            ("score() < score(1) < 10", "expects 0 arguments; got 1"),
        ):
            source = prefix + f"[start]→[local matched = {expression}]→[end]"
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(source, experimental_functions=True)

        void_source = (
            "[☕ = 0]\nfunction empty()\n[function start]→[return]\n"
            "[start]→[local matched = empty() == true]→[end]"
        )
        with self.assertRaisesRegex(CompileError, "does not return a value"):
            compile_source(void_source, experimental_functions=True)

        invalid_comparison = (
            '[☕ = 0]\nfunction label() returns\n'
            '[function start]→[return "coffee"]\n'
            '[start]→[local matched = false]→[matched = label() > 0]→'
            '[chirp("not reached")]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(
            RuntimeError_, "comparison requires a numeric value or two strings",
        ):
            execute(compile_source(invalid_comparison, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_function_comparison_chains_preserve_order_and_short_circuit(self):
        source = Path(__file__).with_name("examples").joinpath(
            "function_comparison_chains.dso",
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\ntrue\nfalse\ntrue\n2\ntrue\nfalse\nfalse\n2\n",
        )

    def test_experimental_function_calls_work_inside_comparison_operands(self):
        source = Path(__file__).with_name("examples").joinpath(
            "function_comparison_expressions.dso",
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\nfalse\ntrue\nfalse\ntrue\n7\ntrue\n8\n",
        )

        invalid_sources = (
            (
                "[☕ = 0]\n[start]→[matched = 0 < absent() + 1 < 3]→[end]",
                "undefined function: absent",
            ),
            (
                "[☕ = 0]\nfunction empty()\n"
                "[function start]→[return]\n"
                "[start]→[matched = 0 < empty() + 1 < 3]→[end]",
                "function empty does not return a value",
            ),
            (
                "[☕ = 0]\nfunction score() returns\n"
                "[function start]→[return 1]\n"
                "[start]→[matched = 0 < score(1) + 1 < 3]→[end]",
                "expects 0 arguments; got 1",
            ),
        )
        for invalid_source, message in invalid_sources:
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

    def test_experimental_function_calls_work_inside_logical_expressions(self):
        source = Path(__file__).with_name("examples").joinpath(
            "function_logical_expressions.dso",
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\nfalse\ntrue\ntrue\nfalse\ntrue\n8\ntrue\ntrue\ntrue\n11\n",
        )

        invalid_sources = (
            (
                "[☕ = 0]\n[start]→[matched = (absent()) && (true)]→[end]",
                "undefined function: absent",
            ),
            (
                "[☕ = 0]\nfunction empty()\n"
                "[function start]→[return]\n"
                "[start]→[matched = (empty()) && (true)]→[end]",
                "function empty does not return a value",
            ),
            (
                "[☕ = 0]\nfunction flag() returns\n"
                "[function start]→[return true]\n"
                "[start]→[matched = (flag(1)) && (true)]→[end]",
                "expects 0 arguments; got 1",
            ),
        )
        for invalid_source, message in invalid_sources:
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

    def test_experimental_functions_work_in_predicate_builtin_arguments(self):
        source = Path(__file__).with_name("examples").joinpath(
            "function_predicate_arguments.dso",
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(
            output.getvalue(),
            "true\ntrue\nfalse\ntrue\ntrue\ntrue\ntrue\n6\n",
        )

        invalid_sources = (
            (
                '[☕ = 0]\n[start]→[if(containsText("x", absent()))]─[true]→[end]\n'
                '        │\n        [false]\n        ↓\n        [end]',
                "undefined function: absent",
            ),
            (
                '[☕ = 0]\nfunction empty()\n[function start]→[return]\n'
                '[start]→[if(containsText("x", empty()))]─[true]→[end]\n'
                '        │\n        [false]\n        ↓\n        [end]',
                "function empty does not return a value",
            ),
            (
                '[☕ = 0]\nfunction marker(value) returns\n'
                '[function start]→[return value]\n'
                '[start]→[if(containsText("x", marker()))]─[true]→[end]\n'
                '        │\n        [false]\n        ↓\n        [end]',
                "expects 1 arguments; got 0",
            ),
        )
        for invalid_source, message in invalid_sources:
            with self.subTest(message=message):
                with self.assertRaisesRegex(CompileError, message):
                    compile_source(invalid_source, experimental_functions=True)

    def test_experimental_chirp_can_output_function_comparisons(self):
        prefix = (
            "[☕ = 0]\nfunction score() returns\n"
            "[function start]→[return 4]\n"
        )
        source = (
            prefix + "[start]→[chirp((score()) > 3)]→"
            "[chirp(3 < (score()))]→[chirp((score() > 3))]→"
            "[chirp(!((score() > 3)))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\ntrue\ntrue\nfalse\n")

        mutation_source = (
            "[☕ = 0]\nfunction change() returns\n"
            "[function start]→[web flag = 2]→[return 1]\n"
            "[start]→[web flag = 1]→[chirp(web flag == change())]→"
            "[chirp(web flag)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(mutation_source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "true\n2\n")

        invalid_comparison = (
            '[☕ = 0]\nfunction label() returns\n'
            '[function start]→[return "coffee"]\n'
            '[start]→[chirp(label() > 0)]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(
            RuntimeError_, "comparison requires a numeric value or two strings",
        ):
            execute(compile_source(invalid_comparison, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_negated_function_comparisons_across_surfaces(self):
        prefix = (
            "[☕ = 0]\nfunction score() returns\n"
            "[function start]→[return 4]\n"
        )
        source = (
            prefix + "[start]→[local not_above = !(score() > 3)]→"
            "[chirp(not_above)]→[chirp(!(3 < score()))]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "false\nfalse\n")

        condition = "[if(!(score() < 3))]"
        branch = prefix + "[start]→" + condition + '─[true]→[chirp("yes")]→[end]\n'
        column = len("[start]→")
        branch += " " * column + "│\n"
        branch += " " * column + "[false]\n"
        branch += " " * column + "↓\n"
        branch += " " * column + '[chirp("no")]→[end]'
        output = io.StringIO()
        execute(compile_source(branch, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "yes\n")

    def test_experimental_functions_return_numeric_values_and_resume_once(self):
        source = (
            "[☕ = 0]\n"
            "function twice(n) returns\n"
            "[function start]→[web answer = add(n, n)]→[return answer]\n"
            "function add(a, b) returns\n"
            "[function start]→[return a + b]\n"
            '[start]→[web result = twice(21)]→[chirp(result)]→[chirp("after")]→[end]'
        )
        program = compile_source(source, experimental_functions=True)
        output = io.StringIO()
        observation = io.StringIO()
        self.assertEqual(execute(program, output, observation=observation), 0)
        self.assertEqual(output.getvalue(), "42\nafter\n")
        transcript = observation.getvalue()
        self.assertEqual(transcript.count('function: [raw] "twice"'), 3)
        self.assertEqual(transcript.count('function: [raw] "add"'), 2)
        self.assertEqual(transcript.count(" finished "), 1)
        self.assertIn(">>[return a + b]<<", transcript)
        self.assertIn('variables: {[raw] "a"=[raw] "21", [raw] "b"=[raw] "21"}', transcript)
        final_frame = transcript.rsplit("[SpiderCam step=", 1)[1]
        self.assertNotIn('[raw] "a"=', final_frame)
        self.assertNotIn('[raw] "b"=', final_frame)

    def test_experimental_function_parameters_are_per_call_and_shared_writes_are_explicit(self):
        source = (
            "[☕ = 0]\nfunction bump(count) returns\n"
            "[function start]→[count = count + 1]→[return count]\n"
            "function set_shared(count)\n"
            "[function start]→[web count = count + 1]→[return]\n"
            "[start]→[web count = 10]→[web result = bump(count)]→[chirp(result)]→"
            "[chirp(count)]→[set_shared(20)]→[chirp(count)]→"
            "[web result = bump(1)]→[chirp(result)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "11\n10\n11\n2\n")

    def test_experimental_void_function_end_returns_without_finishing_program(self):
        source = (
            '[☕ = 0]\nfunction greet()\n'
            '[function start]→[chirp("hello")]→[end]\n'
            '[start]→[greet()]→[greet()]→[chirp("after")]→[end]'
        )
        output = io.StringIO()
        observation = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output, observation=observation)
        self.assertEqual(output.getvalue(), "hello\nhello\nafter\n")
        self.assertEqual(observation.getvalue().count(" finished "), 1)

    def test_experimental_nested_return_assignment_restores_caller_parameters(self):
        source = (
            "[☕ = 0]\nfunction outer(n) returns\n"
            "[function start]→[n = inner(n + 1)]→[return n]\n"
            "function inner(n) returns\n[function start]→[return n + n]\n"
            "[start]→[web n = 10]→[web result = outer(n)]→[chirp(result)]→[chirp(n)]→[end]"
        )
        output = io.StringIO()
        execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "22\n10\n")

    def test_experimental_functions_validate_all_definitions_and_calls(self):
        cases = (
            ("function f(a, a)\n[function start]→[return]", "[f(1, 2)]", "duplicate function parameter"),
            ("function f(a =)\n[function start]→[return]", "[f()]", "invalid or reserved"),
            ("function chirp()\n[function start]→[return]", "[chirp(1)]", "invalid or reserved"),
            ("function f()\n[function start]→[return]\nfunction f()\n[function start]→[return]", "[f()]", "duplicate function definition"),
            ("function f() returns\n[function start]→[return]", "[f()]", "requires a value"),
            ("function f() returns\n[function start]→[end]", "[f()]", "requires a value"),
            ("function f()\n[function start]→[return 1]", "[f()]", "return without a value"),
            ("function f()\n[function start]→[return]", "[web x = f()]", "does not return a value"),
            ("function f(a)\n[function start]→[return]", "[f()]", "expects 1 arguments"),
            ("function f(a)\n[function start]→[return]", "[f(1, 2)]", "expects 1 arguments"),
            ("function f()\n[function start]→[missing()]", '[chirp("unused")]', "at least one [return]"),
            ("function f()\n[function start]→[missing()]→[return]", '[chirp("unused")]', "undefined function"),
            ("function f()\n[function start]→[return]→[chirp(1)]→[end]", "[f()]", "requires 0 output"),
            ("function f()", "[f()]", "missing execution map"),
            ("", "[return]", "only available inside a function"),
            ("", "[missing()]", "undefined function"),
        )
        for definitions, call, message in cases:
            with self.subTest(definitions=definitions, call=call):
                source = f"[☕ = 0]\n{definitions}\n[start]→{call}→[end]"
                with self.assertRaises(CompileError) as caught:
                    compile_source(source, experimental_functions=True)
                self.assertIn(message, str(caught.exception))
        with self.assertRaisesRegex(CompileError, "must precede"):
            compile_source(
                "[☕ = 0]\n[start]→[end]\nfunction f()\n[function start]→[return]",
                experimental_functions=True,
            )

    def test_experimental_recursive_functions_have_bounded_explicit_stack(self):
        source = (
            "[☕ = 0]\nfunction again()\n[function start]→[again()]→[return]\n"
            "[start]→[again()]→[end]"
        )
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "function call depth exceeds 256") as caught:
            execute(
                compile_source(source, experimental_functions=True),
                io.StringIO(), observation=observation,
            )
        self.assertEqual(caught.exception.diagnostic.row, 3)
        self.assertEqual(observation.getvalue().count("function:"), 512)
        self.assertNotIn("finished", observation.getvalue())

    def test_experimental_recursive_functions_accept_exactly_256_active_calls(self):
        prefix = "[function start]→"
        for limit, succeeds in ((255, True), (256, False)):
            body = (
                f"{prefix}[if(n < {limit})]─[true]→[web next = climb(n + 1)]→[return next]\n"
                + " " * len(prefix) + "│\n"
                + " " * len(prefix) + "[false]\n"
                + " " * len(prefix) + "↓\n"
                + " " * len(prefix) + "[return n]"
            )
            program = compile_source(
                f"[☕ = 0]\nfunction climb(n) returns\n{body}\n"
                "[start]→[web result = climb(0)]→[chirp(result)]→[end]",
                experimental_functions=True,
            )
            output = io.StringIO()
            with self.subTest(limit=limit):
                if succeeds:
                    self.assertEqual(execute(program, output), 0)
                    self.assertEqual(output.getvalue(), "255\n")
                else:
                    with self.assertRaisesRegex(RuntimeError_, "function call depth exceeds 256"):
                        execute(program, output)
                    self.assertEqual(output.getvalue(), "")

    def test_experimental_function_calls_do_not_spend_loop_caffeine(self):
        source = (
            "[☕ = 10]\nfunction visit(n)\n[function start]→[chirp(n)]→[return]\n"
            "[start]→[while(true)]─[true]→[visit(1)]→[visit(2)]→[end]\n"
            "        │\n        [false]\n        ↓\n        [end]"
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source, experimental_functions=True), output), 9)
        self.assertEqual(output.getvalue(), "1\n2\n")

    def test_experimental_unreachable_function_boxes_participate_in_strict_check(self):
        source = (
            "[☕ = 0]\nfunction greet()\n[function start]→[return]\n[chirp(99)]→[end]\n"
            "[start]→[greet()]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        self.assertEqual(len(program.warnings), 2)
        self.assertEqual(program.warnings[0].row, 4)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "warning.dso"
            path.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path), "--experimental-functions", "--strict-unreachable"],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn("unreachable box: no path from [function start]", result.stderr)

    def test_experimental_functions_step_return_and_interrupt_before_caller_continues(self):
        source = (
            "[☕ = 0]\nfunction one() returns\n[function start]→[return 1]\n"
            "[start]→[web x = one()]→[chirp(x)]→[end]"
        )
        program = compile_source(source, experimental_functions=True)
        for commands, expected in (("\n" * 5, "1\n"), ("\n" * 3 + "q\n", "")):
            output = io.StringIO()
            observation = io.StringIO()
            if expected:
                self.assertEqual(execute(
                    program, output, observation=observation, step_input=io.StringIO(commands),
                ), 0)
                self.assertEqual(observation.getvalue().count("Enter: next box"), 5)
            else:
                with self.assertRaisesRegex(ExecutionInterrupted, "interrupted by user"):
                    execute(program, output, observation=observation, step_input=io.StringIO(commands))
                self.assertIn(">>[return 1]<<", observation.getvalue())
                self.assertNotIn("finished", observation.getvalue())
            self.assertEqual(output.getvalue(), expected)

    def test_experimental_function_runtime_errors_use_function_source_positions(self):
        source = (
            "[☕ = 0]\nfunction bad() returns\n[function start]→[return missing]\n"
            '[start]→[web result = bad()]→[chirp("after")]→[end]'
        )
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "undefined variable") as caught:
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(caught.exception.diagnostic.row, 3)
        self.assertEqual(caught.exception.diagnostic.offset, 18)
        self.assertEqual(output.getvalue(), "")

    def test_experimental_function_output_failure_does_not_resume_caller(self):
        class BrokenOutput(io.StringIO):
            def flush(self):
                raise OSError("function output flush failed")

        source = (
            '[☕ = 0]\nfunction greet()\n[function start]→[chirp("hello")]→[return]\n'
            '[start]→[greet()]→[chirp("after")]→[end]'
        )
        observation = io.StringIO()
        output = BrokenOutput()
        with self.assertRaisesRegex(RuntimeError_, "function output flush failed"):
            execute(compile_source(source, experimental_functions=True), output, observation=observation)
        self.assertEqual(output.getvalue(), "hello\n")
        self.assertNotIn(">>[return]<<", observation.getvalue())
        self.assertNotIn("finished", observation.getvalue())

    def test_experimental_functions_cli_is_opt_in_and_renders_all_maps(self):
        source = (
            "[☕ = 0]\nfunction add(a, b) returns\n[function start]→[return a + b]\n"
            "[start]→[web result = add(20, 22)]→[chirp(result)]→[end]"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "functions.dso"
            path.write_text(source, encoding="utf-8")
            for command in ("check", "map", "run"):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path), "--experimental-functions"],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if command == "run":
                    self.assertEqual(result.stdout, "42\n")
                elif command == "map":
                    self.assertIn('Function add', result.stdout)
                    self.assertIn("#1 [function start] (3:1) from: (entry)", result.stdout)
                    self.assertIn("#2 [return a + b] (3:18)", result.stdout)
                else:
                    self.assertEqual(result.stdout, "")
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(path)],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("function declarations are not supported", result.stderr)
            for extra in (["--experimental-functions", "--experimental-functions"], []):
                path.write_text(source.replace("function add", "publish function add"), encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(CLI), "check", str(path), "--experimental-functions", *extra],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_future_module_declarations_are_explicitly_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.dso"
            for declaration in (
                'weave "./missing.dso" as greeting',
                "publish function greet()",
                "function greet()",
                "weave",
            ):
                keyword = declaration.split(" ")[0]
                for prefix, row in (("", 1), ("[☕ = 0]\n", 2)):
                    source = prefix + "  " + declaration + '\n[start]→[chirp("later")]→[end]'
                    path.write_text(source, encoding="utf-8")
                    for command in ("check", "map", "run"):
                        for flags in ([], ["--no-source-context"]):
                            with self.subTest(declaration=declaration, row=row, command=command, flags=flags):
                                result = subprocess.run(
                                    [sys.executable, str(CLI), command, str(path), *flags],
                                    capture_output=True, text=True, check=False, timeout=5,
                                )
                                self.assertEqual(result.returncode, 2, result.stderr)
                                self.assertEqual(result.stdout, "")
                                self.assertIn(f":{row}:3: error:", result.stderr)
                                self.assertIn(f"{keyword} declarations are not supported by this CLI", result.stderr)
                                if keyword == "function":
                                    self.assertIn("require --experimental-functions", result.stderr)
                                else:
                                    self.assertIn(
                                        "Modules and user-defined functions are not implemented",
                                        result.stderr,
                                    )
                                self.assertNotIn("cannot read", result.stderr)
                                if flags:
                                    self.assertNotIn(" | ", result.stderr)
                                else:
                                    self.assertIn(">>" + keyword[0] + "<<", result.stderr)

    def test_module_words_in_comments_strings_and_identifiers_are_not_declarations(self):
        source = (
            '[☕ = 0]\n// weave "./missing.dso"\n'
            '// publish function greet()\n// function greet()\n'
            '[start]→[web weave_count = 1]→[chirp(weave_count)]→'
            '[chirp("weave publish function")]→[end]'
        )
        output = io.StringIO()
        execute(compile_source(source), output)
        self.assertEqual(output.getvalue(), "1\nweave publish function\n")
        for word in ("weaver", "publisher", "functional", "wb", "pb", "Weave"):
            with self.subTest(word=word):
                with self.assertRaises(CompileError) as caught:
                    compile_source(f"[☕ = 0]\n{word} something\n[start]→[end]")
                self.assertNotIn("declarations are not supported", str(caught.exception))

    def test_missing_final_newline_is_accepted_and_eof_diagnostics_are_unified(self):
        source = '[☕ = 0]\n[start]→[chirp("done")]→[end]'
        output_by_ending = []
        for ending in ("", "\n"):
            with self.subTest(ending=repr(ending)):
                output = io.StringIO()
                program = compile_source(source + ending)
                execute(program, output)
                output_by_ending.append(output.getvalue())
        self.assertEqual(output_by_ending[0], output_by_ending[1])
        self.assertEqual(output_by_ending[0], "done\n")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.dso"
            for ending in ("", "\n"):
                with self.subTest(ending=repr(ending)):
                    path.write_text(source + ending, encoding="utf-8")
                    for command in ("check", "run"):
                        result = subprocess.run(
                            [sys.executable, str(CLI), command, str(path)],
                            capture_output=True, text=True, check=False, timeout=5,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, "done\n" if command == "run" else "")
                        self.assertEqual(result.stderr, "")

            incomplete_cases = (
                ("[☕ = 0]\n[start]→[", 9, "visible"),
                ("[☕ = 0]\n" + "[start]" + " " * 600 + "[", 608, "truncated"),
                (
                    '[☕ = 0]\n[start]→[chirp("' + "漢" * 200,
                    len('[start]→[chirp("'),
                    "omitted",
                ),
            )
            for invalid, expected_column, context_mode in incomplete_cases:
                for ending in ("", "\n"):
                    with self.subTest(invalid=repr(invalid + ending)):
                        path.write_text(invalid + ending, encoding="utf-8")
                        for command in ("check", "run"):
                            for flags in ([], ["--no-source-context"]):
                                result = subprocess.run(
                                    [sys.executable, str(CLI), command, str(path), *flags],
                                    capture_output=True, text=True, check=False, timeout=5,
                                )
                                self.assertEqual(result.returncode, 2)
                                self.assertEqual(result.stdout, "")
                                self.assertIn(f":2:{expected_column}: error:", result.stderr)
                                if flags:
                                    self.assertNotIn("  2 | ", result.stderr)
                                    self.assertNotIn(">><<", result.stderr)
                                    self.assertNotIn("source context omitted", result.stderr)
                                else:
                                    if context_mode == "visible":
                                        self.assertIn(">>[<<", result.stderr)
                                        self.assertIn("  2 | [start]→>>[<<", result.stderr)
                                    elif context_mode == "truncated":
                                        self.assertIn(">>[<<", result.stderr)
                                        source_line = result.stderr.split("  2 | ", 1)[1].split("\n", 1)[0]
                                        self.assertLessEqual(len(source_line.encode("utf-8")), 512)
                                        self.assertIn("[truncated: left]", source_line)
                                        self.assertTrue(source_line.endswith(" [truncated: left]"))
                                    else:
                                        self.assertIn(
                                            "source context omitted: cannot safely bound this line",
                                            result.stderr,
                                        )
                                        self.assertNotIn("  2 | ", result.stderr)
                                        self.assertNotIn(">><<", result.stderr)

    def test_bom_and_line_ending_normalization(self):
        from drunkspider import normalize_source_text
        self.assertEqual(
            normalize_source_text("\ufeff[☕ = 0]\r\n[start]→[end]\r\n"),
            "[☕ = 0]\n[start]→[end]\n",
        )
        self.assertEqual(normalize_source_text("[☕ = 0]\rlone\r"), "[☕ = 0]\rlone\r")
        with self.assertRaises(CompileError):
            compile_source("[☕ = 0]\rlone")

    def test_bom_and_invalid_newline_combinations(self):
        cases = (
            ("\ufeff[☕ = 0]\r\n[start]→[end]\r\n", None),
            ("[☕ = 0]\r\n\ufeff[start]→[end]", "prohibited character U+FEFF"),
            ("\ufeff[☕ = 0]\r[start]→[end]", "unsupported control character U+000D"),
            ("\ufeff[☕ = 0]\r\r\n[start]→[end]", "unsupported control character U+000D"),
            ("\ufeff\ufeff[☕ = 0]\n[start]→[end]", "prohibited character U+FEFF"),
        )
        for source, expected in cases:
            with self.subTest(source=repr(source)):
                if expected is None:
                    compile_source(source)
                else:
                    with self.assertRaises(CompileError) as caught:
                        compile_source(source)
                    self.assertEqual(str(caught.exception), expected)

    def test_integer_literal_significant_digit_boundaries(self):
        valid = (
            "0" * 100,
            "9" * 33,
            "9" * 34,
            "0" * 40 + "9" * 34,
        )
        invalid = (
            "9" * 35,
            "0" * 40 + "9" * 35,
        )
        for literal in valid:
            with self.subTest(literal=literal[:20] + "...", valid=True):
                source = "[☕ = 0]\n[start]→[chirp(" + literal + ")]→[end]"
                execute(compile_source(source), io.StringIO())
        for literal in invalid:
            with self.subTest(literal=literal[:20] + "...", valid=False):
                source = "[☕ = 0]\n[start]→[chirp(" + literal + ")]→[end]"
                with self.assertRaisesRegex(
                    CompileError, "integer literal exceeds 34 significant digits"
                ):
                    compile_source(source)

    def test_invalid_utf8_reports_location_and_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.dso"
            path.write_bytes(b"[x]\nabcdef\xff")
            for command in ("check", "run"):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path)],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("invalid UTF-8 at byte 11", result.stderr)
                self.assertIn("line 2, byte-column 7, 0xFF", result.stderr)

    def test_diagnostic_truncation_priority_is_fixed(self):
        line = "a" * 300 + "x" + "b" * 300
        marked = bounded_marked_line(line, 300)
        self.assertEqual(
            marked,
            "a" * 189 + ">>x<<" + "b" * 300 + " [truncated: left]",
        )

        left_only = bounded_marked_line("a" * 600 + "x", 600)
        self.assertEqual(left_only, "a" * 489 + ">>x<< [truncated: left]")

    def test_diagnostic_source_line_is_limited_to_512_bytes(self):
        line = "a" * 600
        rendered = Diagnostic(1, 401, "bad").render(
            Path("source.dso"), [line], source_context=True,
        )
        source_line = rendered.split(chr(10) + "  1 | ", 1)[1].split(chr(10), 1)[0]
        self.assertLessEqual(len(source_line.encode("utf-8")), 512)
        self.assertIn(">>a<<", source_line)
        self.assertIn("[truncated:", source_line)

        non_ascii = "a" * 400 + "漢" + "b" * 400
        omitted = Diagnostic(1, 401, "bad").render(
            Path("source.dso"), [non_ascii], source_context=True,
        )
        self.assertIn("source context omitted: cannot safely bound this line", omitted)
        self.assertNotIn("\n  1 | ", omitted)

        eof_line = "[start]" + " " * 600 + "["
        eof_marked = bounded_safe_marked_line(eof_line, len(eof_line))
        self.assertEqual(len(eof_marked.encode("utf-8")), 512)
        self.assertTrue(eof_marked.startswith('[raw] "'))
        self.assertTrue(eof_marked.endswith('[>><< [truncated: left]"'))

    def test_diagnostic_omits_overlong_combining_cluster_instead_of_splitting_it(self):
        cluster = "a" + "\u0301" * 300
        rendered = Diagnostic(1, 1, "bad").render(
            Path("source.dso"), [cluster], source_context=True,
        )
        self.assertIn("location: line 1, column 1", rendered)
        self.assertIn("source context omitted: cannot safely bound this line", rendered)
        self.assertNotIn("\n  1 | ", rendered)

    def test_long_combining_cluster_in_context_is_safely_omitted(self):
        cluster = "e" + "\u0301" * 300
        self.assertEqual(len(cluster.encode("utf-8")), 601)
        left_line = "a" * 300 + cluster + "x"
        right_line = "x" + cluster + "b" * 300
        for line, offset, full in (
            (
                left_line,
                len(left_line) - 1,
                '[raw] "' + "a" * 300 + cluster + '>>x<<"',
            ),
            (
                right_line,
                0,
                '[raw] ">>x<<' + cluster + "b" * 300 + '"',
            ),
        ):
            with self.subTest(offset=offset):
                self.assertGreater(len(full.encode("utf-8")), 512)
                self.assertIsNone(bounded_safe_marked_line(line, offset))

        source = '[☕ = 0]\n[bogus("' + cluster + '")]\n'
        self.assertGreater(len(source.splitlines()[1].encode("utf-8")), 512)
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "long-combining-context.dso"
            path.write_text(source, encoding="utf-8")
            for command in ("check", "run"):
                for no_context in (False, True):
                    arguments = [
                        sys.executable,
                        str(CLI),
                        command,
                        str(path),
                        "--coordinate-mode",
                        "display",
                    ]
                    if no_context:
                        arguments.append("--no-source-context")
                    result = subprocess.run(
                        arguments,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=10,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(":2:1: error:", result.stderr)
                    self.assertIn("unsupported or invalid box", result.stderr)
                    self.assertIn("location: line 2, column 1", result.stderr)
                    self.assertNotIn("  2 | ", result.stderr)
                    self.assertNotIn(">>", result.stderr)
                    if no_context:
                        self.assertNotIn("source context omitted", result.stderr)
                    else:
                        self.assertIn(
                            "source context omitted: cannot safely bound this line",
                            result.stderr,
                        )

    def test_safe_marked_line_escaped_boundaries_are_511_512_and_513_bytes(self):
        for expected_size, padding in ((511, 496), (512, 497)):
            with self.subTest(expected_size=expected_size):
                line = '"' + "a" * padding + "x"
                marked = bounded_safe_marked_line(line, len(line) - 1)
                self.assertEqual(marked, '[raw] "' + '\\"' + "a" * padding + '>>x<<"')
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        line = "a" * 498 + '"' + "x"
        marked = bounded_safe_marked_line(line, len(line) - 1)
        expected = '[raw] "' + "a" * 479 + '\\"' + '>>x<< [truncated: left]"'
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)

    def test_safe_marked_line_escaped_target_boundaries_are_511_512_and_513_bytes(self):
        target = "\t"
        marker = ">>\\u{0009}<<"
        for expected_size, padding in ((511, 487), (512, 488)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + target
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[escaped] "' + "a" * padding + marker + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        line = "a" * 489 + target
        marked = bounded_safe_marked_line(line, len(line) - 1)
        expected = '[escaped] "' + "a" * 470 + marker + ' [truncated: left]"'
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)

    def test_safe_marked_line_eof_after_escaped_context_boundaries(self):
        for expected_size, padding in ((511, 487), (512, 488)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + "\t"
                marked = bounded_safe_marked_line(line, len(line))
                expected = '[escaped] "' + "a" * padding + r"\u{0009}>><<" + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        line = "a" * 489 + "\t"
        marked = bounded_safe_marked_line(line, len(line))
        full = '[escaped] "' + "a" * 489 + r"\u{0009}>><<" + '"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        expected = (
            '[escaped] "' + "a" * 470 + r"\u{0009}>><<"
            + " [truncated: left]\""
        )
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)

    def test_safe_marked_line_eof_after_quote_and_backslash_boundaries(self):
        escaped_tail = r'\"\\'
        for expected_size, padding in ((511, 495), (512, 496)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + '"\\'
                marked = bounded_safe_marked_line(line, len(line))
                expected = '[raw] "' + "a" * padding + escaped_tail + '>><<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        line = "a" * 497 + '"\\'
        marked = bounded_safe_marked_line(line, len(line))
        full = '[raw] "' + "a" * 497 + escaped_tail + '>><<"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        expected = (
            '[raw] "' + "a" * 478 + escaped_tail
            + '>><< [truncated: left]"'
        )
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)

    def test_safe_marked_line_multibyte_boundaries_never_truncates_unsafely(self):
        for expected_size, padding in ((511, 495), (512, 496)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + "漢x"
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[raw] "' + "a" * padding + '漢>>x<<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 497 + "漢x"
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_combines_multibyte_and_escaped_boundaries(self):
        for expected_size, padding in ((511, 491), (512, 492)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + '漢"\\x'
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[raw] "' + "a" * padding + r'漢\"\\>>x<<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 493 + '漢"\\x'
        full = '[raw] "' + "a" * 493 + r'漢\"\\>>x<<"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_multibyte_with_escaped_tab_boundaries(self):
        marker = r">>\u{0009}<<"
        for expected_size, padding in ((511, 484), (512, 485)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + "漢\t"
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[escaped] "' + "a" * padding + "漢" + marker + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 486 + "漢\t"
        full = '[escaped] "' + "a" * 486 + "漢" + marker + '"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_combining_cluster_with_escaped_quote_backslash_boundaries(self):
        cluster = "e\u0301"
        for expected_size, padding in ((511, 491), (512, 492)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + cluster + '"\\x'
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[raw] "' + "a" * padding + cluster + r'\"\\>>x<<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 493 + cluster + '"\\x'
        full = '[raw] "' + "a" * 493 + cluster + r'\"\\>>x<<"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_combining_cluster_with_escaped_tab_boundaries(self):
        cluster = "e\u0301"
        marker = r">>\u{0009}<<"
        for expected_size, padding in ((511, 484), (512, 485)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + cluster + "\t"
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[escaped] "' + "a" * padding + cluster + marker + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 486 + cluster + "\t"
        full = '[escaped] "' + "a" * 486 + cluster + marker + '"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_bidi_escape_with_multibyte_boundaries(self):
        controls = (
            ("\u061c", "061C"),
            ("\u200e", "200E"),
            ("\u200f", "200F"),
            ("\u202a", "202A"),
            ("\u202b", "202B"),
            ("\u202c", "202C"),
            ("\u202d", "202D"),
            ("\u202e", "202E"),
            ("\u2066", "2066"),
            ("\u2067", "2067"),
            ("\u2068", "2068"),
            ("\u2069", "2069"),
        )
        for control, code in controls:
            escaped = "\\u{" + code + "}"
            for expected_size, padding in ((511, 483), (512, 484)):
                with self.subTest(code=code, expected_size=expected_size):
                    line = "a" * padding + "漢" + control + "x"
                    marked = bounded_safe_marked_line(line, len(line) - 1)
                    expected = '[escaped] "' + "a" * padding + "漢" + escaped + ">>x<<\""
                    self.assertEqual(marked, expected)
                    self.assertEqual(len(marked.encode("utf-8")), expected_size)
                    self.assertNotIn(control, marked)
                    self.assertNotIn("[truncated:", marked)

            over_limit = "a" * 485 + "漢" + control + "x"
            full = '[escaped] "' + "a" * 485 + "漢" + escaped + ">>x<<\""
            self.assertEqual(len(full.encode("utf-8")), 513)
            self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_bidi_target_with_multibyte_boundaries(self):
        controls = (
            ("\u061c", "061C"),
            ("\u200e", "200E"),
            ("\u200f", "200F"),
            ("\u202a", "202A"),
            ("\u202b", "202B"),
            ("\u202c", "202C"),
            ("\u202d", "202D"),
            ("\u202e", "202E"),
            ("\u2066", "2066"),
            ("\u2067", "2067"),
            ("\u2068", "2068"),
            ("\u2069", "2069"),
        )
        for control, code in controls:
            marker = ">>\\u{" + code + "}<<"
            for expected_size, padding in ((511, 484), (512, 485)):
                with self.subTest(code=code, expected_size=expected_size):
                    line = "a" * padding + "漢" + control
                    marked = bounded_safe_marked_line(line, len(line) - 1)
                    expected = '[escaped] "' + "a" * padding + "漢" + marker + '"'
                    self.assertEqual(marked, expected)
                    self.assertEqual(len(marked.encode("utf-8")), expected_size)
                    self.assertNotIn(control, marked)
                    self.assertNotIn("[truncated:", marked)

            over_limit = "a" * 486 + "漢" + control
            full = '[escaped] "' + "a" * 486 + "漢" + marker + '"'
            self.assertEqual(len(full.encode("utf-8")), 513)
            self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_line_separator_targets_with_multibyte_boundaries(self):
        for character, escaped in (("\u2028", r"\u{2028}"), ("\u2029", r"\u{2029}")):
            marker = ">>" + escaped + "<<"
            for expected_size, padding in ((511, 484), (512, 485)):
                with self.subTest(character=escaped, expected_size=expected_size):
                    line = "a" * padding + "漢" + character
                    marked = bounded_safe_marked_line(line, len(line) - 1)
                    expected = '[escaped] "' + "a" * padding + "漢" + marker + '"'
                    self.assertEqual(marked, expected)
                    self.assertEqual(len(marked.encode("utf-8")), expected_size)
                    self.assertNotIn(character, marked)
                    self.assertNotIn("[truncated:", marked)

            over_limit = "a" * 486 + "漢" + character
            full = '[escaped] "' + "a" * 486 + "漢" + marker + '"'
            self.assertEqual(len(full.encode("utf-8")), 513)
            self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit) - 1))

    def test_safe_marked_line_eof_multibyte_context_boundaries(self):
        for expected_size, padding in ((511, 496), (512, 497)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + "漢"
                marked = bounded_safe_marked_line(line, len(line))
                expected = '[raw] "' + "a" * padding + "漢>><<" + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit = "a" * 498 + "漢"
        full = '[raw] "' + "a" * 498 + "漢>><<" + '"'
        self.assertEqual(len(full.encode("utf-8")), 513)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit)))

    def test_safe_marked_line_eof_after_combining_sequence_boundaries(self):
        cluster = "e" + "\u0301" * 30
        cluster_bytes = len(cluster.encode("utf-8"))
        for expected_size, padding in ((511, 438), (512, 439)):
            with self.subTest(expected_size=expected_size):
                line = "a" * padding + cluster
                marked = bounded_safe_marked_line(line, len(line))
                expected = '[raw] "' + "a" * padding + cluster + '>><<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertTrue(marked.endswith(cluster + '>><<"'))

        over_limit = "a" * 440 + cluster
        full = '[raw] "' + "a" * 440 + cluster + '>><<"'
        self.assertEqual(len(full.encode("utf-8")), 512 + 1)
        self.assertEqual(cluster_bytes, 61)
        self.assertIsNone(bounded_safe_marked_line(over_limit, len(over_limit)))

    def test_safe_marked_line_combining_cluster_adjacent_to_marker_boundaries(self):
        cluster = "e" + "\u0301" * 30
        self.assertEqual(len(cluster.encode("utf-8")), 61)
        for expected_size, padding in ((511, 437), (512, 438)):
            with self.subTest(expected_size=expected_size, side="left"):
                line = "a" * padding + cluster + "x"
                marked = bounded_safe_marked_line(line, len(line) - 1)
                expected = '[raw] "' + "a" * padding + cluster + '>>x<<"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

            with self.subTest(expected_size=expected_size, side="right"):
                line = "x" + cluster + "b" * padding
                marked = bounded_safe_marked_line(line, 0)
                expected = '[raw] ">>x<<' + cluster + "b" * padding + '"'
                self.assertEqual(marked, expected)
                self.assertEqual(len(marked.encode("utf-8")), expected_size)
                self.assertNotIn("[truncated:", marked)

        over_limit_left = "a" * 439 + cluster + "x"
        over_limit_right = "x" + cluster + "b" * 439
        over_limit_cases = (
            (
                over_limit_left,
                len(over_limit_left) - 1,
                '[raw] "' + "a" * 439 + cluster + '>>x<<"',
            ),
            (
                over_limit_right,
                0,
                '[raw] ">>x<<' + cluster + "b" * 439 + '"',
            ),
        )
        for line, offset, full in over_limit_cases:
            with self.subTest(offset=offset):
                self.assertEqual(len(full.encode("utf-8")), 513)
                self.assertIsNone(bounded_safe_marked_line(line, offset))

    def test_safe_marked_line_label_tracks_only_the_visible_excerpt(self):
        omitted_left_tab = "\t" + "a" * 300 + "x" + "b" * 300
        raw_excerpt = bounded_safe_marked_line(omitted_left_tab, 302)
        expected_raw = (
            '[raw] "' + "a" * 181 + "x>>b<<" + "b" * 299 + " [truncated: left]\""
        )
        self.assertEqual(raw_excerpt, expected_raw)
        self.assertEqual(len(raw_excerpt.encode("utf-8")), 512)

    def test_safe_marked_line_two_sided_truncation_label_and_marker(self):
        omitted_tab = "\t" + "a" * 600 + "x" + "b" * 600
        raw_excerpt = bounded_safe_marked_line(omitted_tab, 601)
        expected_raw = (
            '[raw] "' + "a" * 238 + ">>x<<" + "b" * 237
            + " [truncated: left,right]\""
        )
        self.assertEqual(raw_excerpt, expected_raw)
        self.assertEqual(len(raw_excerpt.encode("utf-8")), 512)

        marked_tab = "a" * 600 + "\t" + "b" * 600
        escaped_excerpt = bounded_safe_marked_line(marked_tab, 600)
        expected_escaped = (
            '[escaped] "' + "a" * 232 + ">>\\u{0009}<<" + "b" * 232
            + " [truncated: left,right]\""
        )
        self.assertEqual(escaped_excerpt, expected_escaped)
        self.assertEqual(len(escaped_excerpt.encode("utf-8")), 512)

    def test_safe_marked_line_maximizes_context_before_balancing(self):
        line = "a" * 300 + "X" + "b" * 300
        marked = bounded_safe_marked_line(line, 300)
        expected = (
            '[raw] "' + "a" * 181 + ">>X<<" + "b" * 300
            + " [truncated: left]\""
        )
        balanced = (
            '[raw] "' + "a" * 237 + ">>X<<" + "b" * 237
            + " [truncated: left,right]\""
        )
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)
        self.assertEqual(len(balanced.encode("utf-8")), 511)
        self.assertGreater(181 + 300, 237 + 237)

    def test_cli_source_context_maximizes_total_before_balancing(self):
        source = "[☕ = 0]\n" + " " * 300 + "X" + " " * 300 + "\n"
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context-priority.dso"
            path.write_text(source, encoding="utf-8")
            expected = (
                "  2 | [raw] \"" + " " * 181 + ">>X<<" + " " * 300
                + " [truncated: left]\""
            )
            for command in ("check", "run"):
                result = _subprocess_run(
                    [
                        sys.executable,
                        str(CLI),
                        command,
                        str(path),
                        "--coordinate-mode",
                        "display",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                    env=environment,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(":2:301: error:", result.stderr)
                self.assertEqual(
                    next(line for line in result.stderr.splitlines() if line.startswith("  2 | ")),
                    expected,
                )
                self.assertEqual(len(expected.removeprefix("  2 | ").encode("utf-8")), 512)

    def test_safe_marked_line_matches_exhaustive_reference_candidates(self):
        def reference(line, offset):
            chars = list(line)
            index = min(max(offset, 0), len(chars))
            at_end = index == len(chars)
            left = chars[:index]
            target = "" if at_end else chars[index]
            right = chars[index + (not at_end):]

            def escaped_token(char):
                return {
                    "\t": r"\u{0009}", "\x01": r"\u{0001}", '"': r'\"', "\\": r"\\",
                }.get(char, char)

            candidates = []
            for omitted_left in range(len(left) + 1):
                for omitted_right in range(len(right) + 1):
                    left_text = "".join(left[omitted_left:])
                    right_text = "".join(right[:len(right) - omitted_right])
                    truncated_left = omitted_left > 0
                    truncated_right = omitted_right > 0
                    if truncated_left and truncated_right:
                        suffix = " [truncated: left,right]"
                    elif truncated_left:
                        suffix = " [truncated: left]"
                    elif truncated_right:
                        suffix = " [truncated: right]"
                    else:
                        suffix = ""
                    excerpt = left_text + target + right_text
                    label = "[escaped]" if "\t" in excerpt or "\x01" in excerpt else "[raw]"
                    body = (
                        "".join(map(escaped_token, left[omitted_left:]))
                        + ">>" + escaped_token(target) + "<<"
                        + "".join(map(escaped_token, right[:len(right) - omitted_right]))
                        + suffix
                    )
                    rendered = f'{label} "{body}"'
                    size = len(rendered.encode("utf-8"))
                    if size <= 512:
                        left_bytes = sum(len(escaped_token(char).encode("utf-8")) for char in left[omitted_left:])
                        right_bytes = sum(len(escaped_token(char).encode("utf-8")) for char in right[:len(right) - omitted_right])
                        candidates.append((
                            (-left_bytes - right_bytes, abs(left_bytes - right_bytes), -left_bytes),
                            rendered,
                        ))
            return min(candidates)[1] if candidates else None

        cases = (
            ("\t" + "a" * 268 + '"' + "\\" + "x" + "b" * 270, 271),
            ("a" * 270 + "\t" + "b" * 270, 270),
            ("a" * 12 + "e\u0301" + "\x01" + "b" * 12, 12),
        )
        for line, offset in cases:
            with self.subTest(offset=offset, prefix=line[:3], suffix=line[-3:]):
                self.assertEqual(
                    bounded_safe_marked_line(line, offset),
                    reference(line, offset),
                )

        visible_tab = "a" * 300 + "\t" + "b" * 300
        escaped_excerpt = bounded_safe_marked_line(visible_tab, 302)
        expected_escaped = (
            '[escaped] "' + "a" * 170 + "\\u{0009}b>>b<<" + "b" * 298
            + " [truncated: left]\""
        )
        self.assertEqual(escaped_excerpt, expected_escaped)
        self.assertEqual(len(escaped_excerpt.encode("utf-8")), 512)

        omitted_right_tab = "a" * 300 + "x" + "b" * 300 + "\t"
        raw_excerpt = bounded_safe_marked_line(omitted_right_tab, 302)
        expected_raw = (
            '[raw] "' + "a" * 300 + "xb>>b<<" + "b" * 178 + " [truncated: right]\""
        )
        self.assertEqual(raw_excerpt, expected_raw)
        self.assertEqual(len(raw_excerpt.encode("utf-8")), 512)

    def test_safe_marked_line_handles_very_long_ascii_context(self):
        line = "a" * 100_000 + "X" + "b" * 100_000
        marked = bounded_safe_marked_line(line, 100_000)
        expected = (
            '[raw] "' + "a" * 238 + ">>X<<" + "b" * 237
            + " [truncated: left,right]\""
        )
        self.assertEqual(marked, expected)
        self.assertEqual(len(marked.encode("utf-8")), 512)

    def test_safe_display_escapes_controls_bidi_and_quotes_without_ambiguity(self):
        self.assertEqual(safe_display("literal \\u{001B}"), '[raw] "literal \\\\u{001B}"')
        self.assertEqual(safe_display("\x1b"), '[escaped] "\\u{001B}"')
        self.assertEqual(safe_display("\udcff\udce2\udc82"), '[escaped] "\\xFF\\xE2\\x82"')
        self.assertEqual(
            safe_display('"\\\t\u202e\u200b\ufeff'),
            '[escaped] "\\"\\\\\\u{0009}\\u{202E}\\u{200B}\\u{FEFF}"',
        )
        self.assertEqual(
            safe_display("\u061c\u200e\u200f\u2028\u2029\u2066\u2069"),
            '[escaped] "\\u{061C}\\u{200E}\\u{200F}\\u{2028}\\u{2029}\\u{2066}\\u{2069}"',
        )
        controls = "".join(map(chr, [*range(0x20), 0x7F, *range(0x80, 0xA0)]))
        expected = "".join(f"\\u{{{ord(char):04X}}}" for char in controls)
        self.assertEqual(safe_display(controls), f'[escaped] "{expected}"')
        self.assertIn("[raw]", bounded_safe_marked_line("x", 0))

    def test_safe_display_covers_exact_bidi_control_set(self):
        bidi_controls = (
            0x061C, 0x200E, 0x200F,
            0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
            0x2066, 0x2067, 0x2068, 0x2069,
        )
        self.assertEqual(BIDI_CONTROL_CODEPOINTS, frozenset(bidi_controls))
        text = "".join(map(chr, bidi_controls))
        expected = "".join(f"\\u{{{codepoint:04X}}}" for codepoint in bidi_controls)
        self.assertEqual(safe_display(text), f'[escaped] "{expected}"')
        self.assertEqual(safe_display("\u200c\u200d\u2065\u206a"), '[raw] "\u200c\u200d\u2065\u206a"')

    def test_cli_escapes_non_utf8_source_filename_bytes(self):
        if os.name != "posix":
            self.skipTest("requires byte-preserving POSIX filenames")
        with tempfile.TemporaryDirectory() as directory:
            source_path = os.fsencode(directory) + b"/caf\xc3\xa9-\xff\xe2\x82"
            result = subprocess.run(
                [
                    os.fsencode(sys.executable),
                    os.fsencode(CLI),
                    b"check",
                    source_path,
                ],
                capture_output=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(
            b'[escaped] "' + os.fsencode(directory) + b'/caf\xc3\xa9-\\xFF\\xE2\\x82"',
            result.stderr,
        )
        self.assertNotIn(b"\\udcff", result.stderr)

    def test_diagnostics_and_spidercam_escape_external_text(self):
        rendered = Diagnostic(
            1, 1, 'bad\t"\\u{001B}', hint="hint\u2028\u2029\u200b\ufeff",
        ).render(Path("source\u202e\ufeff.dso"), ["// \u202e"], source_context=True)
        self.assertIn('[escaped] "source\\u{202E}\\u{FEFF}.dso":1:1', rendered)
        self.assertIn('[escaped] "bad\\u{0009}\\"\\\\u{001B}"', rendered)
        self.assertIn('[escaped] ">>/<</ \\u{202E}"', rendered)
        self.assertIn(
            '[escaped] "hint\\u{2028}\\u{2029}\\u{200B}\\u{FEFF}"', rendered,
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "safe.dso"
            path.write_text(
                '[☕ = 0]\n// bidi: \u202e zero-width-space: \u200b\n'
                '[start]→[web n = 1]→[chirp(n)]→[chirp("\\u{001B}")]→[end]',
                encoding="utf-8",
            )
            result = _subprocess_run(
                [sys.executable, str(CLI), "run", str(path), "--spidercam"],
                capture_output=True, text=True, check=False, timeout=5,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "1\n\x1b\n")
        self.assertNotIn("\u202e", result.stderr)
        self.assertNotIn("\u200b", result.stderr)
        self.assertNotIn("\x1b", result.stderr)
        self.assertIn(
            '[escaped] "// bidi: \\u{202E} zero-width-space: \\u{200B}"',
            result.stderr,
        )
        self.assertEqual(
            result.stderr.count(
                "[SpiderCam] Note: source characters are escaped for safe display;"
            ),
            1,
        )
        self.assertIn('variables: {[raw] "n"=[raw] "1"}', result.stderr)

    def test_diagnostic_marks_line_end_as_a_boundary(self):
        diagnostic = Diagnostic(2, 7, "bad", hint="hint")
        rendered = diagnostic.render(
            Path("source.dso"), ["first", "漢字ABC"], source_context=True,
        )
        self.assertIn(f"  2 | {safe_display('漢字ABC>><<')}", rendered)

        past_end = Diagnostic(2, 20, "bad").render(
            Path("source.dso"), ["first", "漢字ABC"], source_context=True,
        )
        self.assertIn(f"  2 | {safe_display('漢字ABC>><<')}", past_end)

    def test_cli_version_is_standalone_and_reports_both_versions(self):
        output = subprocess.run(
            [sys.executable, str(CLI), "--version"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(output.returncode, 0)
        self.assertEqual(
            output.stdout,
            "DrunkSpider 0.1-preview\ndisplay Unicode 18.0.0 (experimental)\n",
        )
        self.assertEqual(output.stderr, "")

        for arguments in (["--version", "check"], ["--version=bad"]):
            output = subprocess.run(
                [sys.executable, str(CLI), *arguments],
                capture_output=True, text=True, check=False, timeout=5,
            )
            self.assertEqual(output.returncode, 2, arguments)
            self.assertEqual(output.stdout, "")
            self.assertTrue(output.stderr)

    def test_cli_help_describes_display_unicode_scope(self):
        output = subprocess.run(
            [sys.executable, str(CLI), "--help"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(output.returncode, 0)
        self.assertEqual(output.stderr, "")
        help_text = " ".join(output.stdout.split())
        self.assertIn("Unicode 18.0.0", help_text)
        self.assertIn("limited grapheme support", help_text)
        self.assertIn("unsupported clusters are errors", help_text)

    def test_cli_help_precedes_other_invalid_arguments(self):
        expected = subprocess.run(
            [sys.executable, str(CLI), "--help"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(expected.returncode, 0)
        for arguments in (
            ["chek", "--help"],
            ["--not-a-real-option", "--help"],
            ["run", "--spidercam=bad", "--help"],
        ):
            with self.subTest(arguments=arguments):
                output = subprocess.run(
                    [sys.executable, str(CLI), *arguments],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(output.returncode, 0)
                self.assertEqual(output.stdout, expected.stdout)
                self.assertEqual(output.stderr, "")

        literal_help = subprocess.run(
            [sys.executable, str(CLI), "--", "--help"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(literal_help.returncode, 2)
        self.assertEqual(literal_help.stdout, "")

    def test_cli_version_conflicts_with_help_in_either_order(self):
        for arguments in (
            ["--version", "--help"],
            ["--help", "--version"],
        ):
            with self.subTest(arguments=arguments):
                output = subprocess.run(
                    [sys.executable, str(CLI), *arguments],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                self.assertEqual(output.returncode, 2)
                self.assertEqual(output.stdout, "")
                self.assertIn("--version must be specified alone", output.stderr)

    def test_cli_end_of_options_allows_version_named_source_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "--version"
            path.write_text(
                '[☕ = 0]\n[start]→[chirp("Hello, World!")]\n'
                '                    ↓\n                    [end]\n',
                encoding="utf-8",
            )
            for command, expected_stdout in (
                ("check", ""),
                ("run", "Hello, World!\n"),
            ):
                with self.subTest(command=command):
                    output = subprocess.run(
                        [sys.executable, str(CLI), command, "--", "--version"],
                        cwd=directory,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=5,
                    )
                    self.assertEqual(output.returncode, 0, output.stderr)
                    self.assertEqual(output.stdout, expected_stdout)
                    self.assertEqual(output.stderr, "")

    def test_command_typo_diagnostics(self):
        examples = (
            ("chrip(1)", "chirp"), ("chirpp(1)", "chirp"), ("chir(1)", "chirp"),
            ("Chirp(1)", "chirp"), ("whlie (true)", "while"), ("fi(true)", "if"),
            ("strat", "start"), ("edn", "end"), ("wbe count = 0", "web"),
            ('chrip("ok")', "chirp"), ("  chrip(1)  ", "chirp"),
            ("iff(true)", None), ("chrip(1, 2)", None), ("chrip (1)", None),
            ("chirp (1)", None), ("strat(1)", None), ("and", None),
            ("wab count = 0", None), ("ch-rip(1)", None), (r'chrip("\q")', None),
            ("chrip(99999999999999999999999999999999999)", None),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "command.dso"
            for content, candidate in examples:
                path.write_text(f"[☕ = 0]\n[start]→[{content}]→[end]\n", encoding="utf-8")
                for command in ("check", "run"):
                    for flags in ([], ["--no-source-context"]):
                        with self.subTest(content=content, command=command, flags=flags):
                            result = subprocess.run(
                                [sys.executable, str(CLI), command, str(path), *flags],
                                capture_output=True, text=True, timeout=5, check=False,
                            )
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn("error:", result.stderr)
                            if candidate:
                                offset = 10 + len(content) - len(content.lstrip(" "))
                                self.assertIn(f":2:{offset}: error:", result.stderr)
                                self.assertIn(f"Guess: this command may be a typo for {candidate}.", result.stderr)
                            else:
                                self.assertNotIn("Guess: this command", result.stderr)
            path.write_text("[☕ = 0]\n[start]→[strat = 7]→[chirp(strat)]→[end]\n", encoding="utf-8")
            for command, output in (("check", ""), ("run", "7\n")):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path)],
                    capture_output=True, text=True, timeout=5, check=False,
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, output, ""))

    def test_exit_label_diagnostics(self):
        examples = (
            ("ture", 10, "typo for true"),
            ("fales", 10, "typo for false"),
            (" true", 10, "Remove the spaces"),
            ("true ", 14, "Remove the spaces"),
            (" true ", 10, "Remove the spaces"),
            (" false", 10, "Remove the spaces"),
            ("false ", 15, "Remove the spaces"),
            (" false ", 10, "Remove the spaces"),
            (" ture ", 9, None),
            ("if(ture)", 9, None),
            ("trues", 9, None),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "label.dso"
            for content, column, hint in examples:
                path.write_text(f"[☕ = 0]\n[start]→[{content}]→[end]\n", encoding="utf-8")
                for command in ("check", "run"):
                    for flags in ([], ["--no-source-context"]):
                        with self.subTest(content=content, command=command, flags=flags):
                            result = subprocess.run(
                                [sys.executable, str(CLI), command, str(path), *flags],
                                capture_output=True, text=True, timeout=5, check=False,
                            )
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(f":2:{column}: error:", result.stderr)
                            if hint:
                                self.assertIn(hint, result.stderr)
                            else:
                                self.assertNotIn("typo for", result.stderr)
                                self.assertNotIn("Remove the spaces", result.stderr)
                            if flags:
                                self.assertNotIn("  2 | ", result.stderr)
            path.write_text('[☕ = 0]\n[start]→[chirp("漢")]→[ture]→[end]\n', encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CLI), "check", str(path)],
                capture_output=True, text=True, timeout=5, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(":2:23: error:", result.stderr)
            environment = os.environ.copy()
            environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
            for content, column in (
                (" true", 23),
                ("true ", 27),
                (" true ", 23),
                (" false", 23),
                ("false ", 28),
                (" false ", 23),
            ):
                path.write_text(
                    f'[☕ = 0]\n[start]→[chirp("漢")]→[{content}]→[end]\n',
                    encoding="utf-8",
                )
                for command in ("check", "run"):
                    for coordinate_mode in ("legacy", "display"):
                        with self.subTest(
                            content=content,
                            command=command,
                            coordinate_mode=coordinate_mode,
                        ):
                            result = subprocess.run(
                                [
                                    sys.executable,
                                    str(CLI),
                                    command,
                                    str(path),
                                    "--coordinate-mode",
                                    coordinate_mode,
                                ],
                                capture_output=True,
                                text=True,
                                timeout=5,
                                check=False,
                                env=environment,
                            )
                            self.assertEqual(result.returncode, 2)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(f":2:{column}: error:", result.stderr)
                            self.assertIn("Remove the spaces", result.stderr)
            path.write_text("[☕ = 0]\n[start]→[ture = 7]→[chirp(ture)]→[end]\n", encoding="utf-8")
            for command, output in (("check", ""), ("run", "7\n")):
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path)],
                    capture_output=True, text=True, timeout=5, check=False,
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, output, ""))

    def test_warning_write_or_flush_failure_prevents_execution(self):
        class FailOnce(io.StringIO):
            def __init__(self, fail_on):
                super().__init__()
                self.fail_on = fail_on
                self.failed = False

            def write(self, text):
                if self.fail_on == "write" and not self.failed:
                    self.failed = True
                    super().write(text[:8])
                    raise OSError("write failed")
                return super().write(text)

            def flush(self):
                if self.fail_on == "flush" and not self.failed:
                    self.failed = True
                    raise OSError("flush failed")
                return super().flush()

        with tempfile.TemporaryDirectory() as directory:
            broken = Path(directory) / "broken.dso"
            broken.write_text("[☕ = 0]\n[start]→[end]\n[chirp(1)]", encoding="utf-8")
            for path in (FIXTURES / "unreachable.dso", broken):
                for command in ("check", "run"):
                    for failure in ("write", "flush"):
                        with self.subTest(path=path, command=command, failure=failure):
                            stderr = FailOnce(failure)
                            stdout = io.StringIO()
                            with patch("sys.stderr", stderr), patch("sys.stdout", stdout), patch(
                                "drunkspider.execute"
                            ) as execute_mock:
                                status = main([command, str(path)])
                            self.assertEqual(status, 1)
                            self.assertEqual(stdout.getvalue(), "")
                            execute_mock.assert_not_called()
                            self.assertIn(f"warning output failed;", stderr.getvalue())
                            self.assertIn(f"{failure} failed", stderr.getvalue())

            warnings = (
                Diagnostic(1, 1, "first warning", severity="warning"),
                Diagnostic(1, 2, "second warning", severity="warning"),
            )
            for failure in ("write", "flush"):
                with self.subTest(failure=failure, multiple_warnings=True):
                    stderr = FailOnce(failure)
                    self.assertFalse(report_warnings(
                        warnings,
                        Path("source.dso"),
                        [],
                        source_context=False,
                        output=stderr,
                    ))
                    self.assertNotIn("second warning", stderr.getvalue())
                    self.assertIn("warning output failed;", stderr.getvalue())

    def test_compile_diagnostic_output_failure_stops_reporting(self):
        class FailOnce(io.StringIO):
            def __init__(self, fail_on):
                super().__init__()
                self.fail_on = fail_on
                self.failed = False

            def write(self, text):
                if self.fail_on == "write" and not self.failed:
                    self.failed = True
                    super().write(text[:8])
                    raise OSError("write failed")
                return super().write(text)

            def flush(self):
                if self.fail_on == "flush" and not self.failed:
                    self.failed = True
                    raise OSError("flush failed")
                return super().flush()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.dso"
            path.write_text("[☕ = 0]\n[start]→[unknown]→[end]", encoding="utf-8")
            for command in ("check", "run"):
                for failure in ("write", "flush"):
                    with self.subTest(command=command, failure=failure):
                        stderr = FailOnce(failure)
                        stdout = io.StringIO()
                        with patch("sys.stderr", stderr), patch("sys.stdout", stdout):
                            status = main([command, str(path)])
                        self.assertEqual(status, 1)
                        self.assertEqual(stdout.getvalue(), "")
                        self.assertIn("diagnostic output failed;", stderr.getvalue())
                        self.assertIn(f"{failure} failed", stderr.getvalue())

            for failure in ("write", "flush"):
                with self.subTest(failure=failure, multiple_diagnostics=True):
                    stderr = FailOnce(failure)
                    produced = []

                    def diagnostics():
                        for message in ("first", "second"):
                            produced.append(message)
                            yield message

                    self.assertFalse(report_diagnostics(
                        diagnostics(), path, output=stderr, kind="diagnostic",
                    ))
                    self.assertEqual(produced, ["first"])
                    self.assertIn("diagnostic output failed;", stderr.getvalue())

    def test_runtime_diagnostic_output_failure_returns_without_traceback(self):
        class FailOnce(io.StringIO):
            def __init__(self, fail_on):
                super().__init__()
                self.fail_on = fail_on
                self.failed = False

            def write(self, text):
                if self.fail_on == "write" and not self.failed:
                    self.failed = True
                    super().write(text[:8])
                    raise OSError("write failed")
                return super().write(text)

            def flush(self):
                if self.fail_on == "flush" and not self.failed:
                    self.failed = True
                    raise OSError("flush failed")
                return super().flush()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runtime-error.dso"
            path.write_text(
                "[☕ = 0]\n[start]→[chirp(missing)]→[end]", encoding="utf-8",
            )
            for failure in ("write", "flush"):
                with self.subTest(failure=failure):
                    stderr = FailOnce(failure)
                    stdout = io.StringIO()
                    with patch("sys.stderr", stderr), patch("sys.stdout", stdout):
                        status = main(["run", str(path)])
                    self.assertEqual(status, 1)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertIn("diagnostic output failed;", stderr.getvalue())
                    self.assertIn(f"{failure} failed", stderr.getvalue())

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/dev/full").exists(), "requires /dev/full")
    def test_warning_output_to_dev_full_does_not_start_execution(self):
        for command in ("check", "run"):
            with self.subTest(command=command), open("/dev/full", "wb") as stderr:
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(FIXTURES / "unreachable.dso")],
                    stdout=subprocess.PIPE, stderr=stderr, check=False, timeout=5,
                )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/dev/full").exists(), "requires /dev/full")
    def test_error_diagnostics_to_dev_full_exit_nonzero_without_stdout(self):
        cases = (
            ("check", FIXTURES / "broken_path.dso"),
            ("run", FIXTURES / "broken_path.dso"),
            ("run", FIXTURES / "missing_variable.dso"),
        )
        for command, path in cases:
            with self.subTest(command=command, path=path.name), open("/dev/full", "wb") as stderr:
                result = subprocess.run(
                    [sys.executable, str(CLI), command, str(path)],
                    stdout=subprocess.PIPE, stderr=stderr, check=False, timeout=5,
                )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")

    def test_report_error_does_not_replace_imported_hosts_stderr(self):
        class BrokenOutput(io.StringIO):
            def flush(self):
                raise OSError("flush failed")

        original_stderr = sys.stderr
        broken_stderr = BrokenOutput()
        with patch("sys.stderr", broken_stderr):
            self.assertFalse(report_error("error", broken_stderr))
            self.assertIs(sys.stderr, broken_stderr)
        self.assertIs(sys.stderr, original_stderr)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/dev/full").exists(), "requires /dev/full")
    def test_spidercam_output_to_dev_full_stops_before_program_output(self):
        for flags in (["--spidercam"], ["--spidercam-step"]):
            with self.subTest(flags=flags), open("/dev/full", "wb") as stderr:
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(HELLO), *flags],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr,
                    check=False, timeout=5,
                )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")

    def test_no_source_context_for_diagnostics_and_spidercam(self):
        cases = (
            ("check", "broken_path.dso", 2, "error: broken path", "line 7, column 10"),
            ("run", "broken_path.dso", 2, "error: broken path", "line 7, column 10"),
            ("check", "unreachable.dso", 0, "warning: unreachable box", "line 5, column 1"),
            ("run", "unreachable.dso", 0, "warning: unreachable box", "line 5, column 1"),
            ("run", "missing_variable.dso", 1, "error: undefined variable: count", "line 5, column 9"),
        )
        for command, name, status, message, location in cases:
            for before in (False, True):
                source = str(FIXTURES / name)
                args = ["--no-source-context", source] if before else [source, "--no-source-context"]
                result = subprocess.run(
                    [sys.executable, str(CLI), command, *args],
                    capture_output=True, text=True, check=False, timeout=5,
                )
                with self.subTest(command=command, name=name, before=before):
                    self.assertEqual(result.returncode, status, result.stderr)
                    self.assertEqual(
                        result.stdout,
                        "On the path!\n" if command == "run" and name == "unreachable.dso" else "",
                    )
                    self.assertIn(message, result.stderr)
                    self.assertIn(location, result.stderr)
                    self.assertIn("hint:", result.stderr)
                    self.assertNotRegex(result.stderr, r"(?m)^  \d+ \| ")
                    self.assertNotIn(">>", result.stderr)
        duplicate = subprocess.run(
            [sys.executable, str(CLI), "check", str(HELLO), "--no-source-context", "--no-source-context"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(duplicate.returncode, 2)
        self.assertIn("may only be specified once", duplicate.stderr)
        observed = subprocess.run(
            [sys.executable, str(CLI), "run", str(HELLO), "--spidercam", "--no-source-context"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(observed.returncode, 0, observed.stderr)
        self.assertIn("[SpiderCam", observed.stderr)
        self.assertIn("[start]", observed.stderr)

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
assert '[raw] "n"=[raw] "' + value + '"' in observation.getvalue()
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

    def test_map_cli_previews_source_and_box_connections(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "map", str(HELLO)],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(result.stdout.startswith("Source:\n   1 | [☕ = 10]\n"))
        self.assertIn("Execution boxes (source code-point columns):\n", result.stdout)
        self.assertIn("  #1 [start] (3:1) from: (entry) | next: #2\n", result.stdout)
        self.assertIn(
            '  #2 [chirp("Hello, World!")] (3:11) from: #1 | next: #3\n',
            result.stdout,
        )
        self.assertIn("  #3 [end] (3:38) from: #2 | next: (exit)\n", result.stdout)

        branch = subprocess.run(
            [sys.executable, str(CLI), "map", str(FIXTURES / "branch.dso")],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(branch.returncode, 0, branch.stderr)
        self.assertIn("next: true: #", branch.stdout)
        self.assertIn(", false: #", branch.stdout)

        unreachable = subprocess.run(
            [sys.executable, str(CLI), "map", str(FIXTURES / "unreachable.dso")],
            capture_output=True, text=True, check=False, timeout=5,
        )
        self.assertEqual(unreachable.returncode, 0, unreachable.stderr)
        self.assertIn("[unreachable]", unreachable.stdout)
        self.assertIn("warning: unreachable box", unreachable.stderr)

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

    def test_coordinate_mode_is_opt_in_and_expands_display_cells(self):
        source = (
            '[☕ = 0]\n[start]→[chirp("漢")]\n'
            + " " * 20 + "↓\n"
            + " " * 20 + "[end]"
        )

        class FixtureWidthData:
            def display_segments(self, text):
                return tuple(
                    (index, index + 1, 2 if character == "漢" else 1)
                    for index, character in enumerate(text)
                )

            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))

        with self.assertRaisesRegex(CompileError, "Unicode cell alignment"):
            compile_source(source)
        with patch("drunkspider.load_display_width_data", return_value=FixtureWidthData()):
            program = compile_source(source, coordinate_mode="display")
        output = io.StringIO()
        observation = io.StringIO()
        self.assertEqual(execute(program, output, observation=observation), 0)
        self.assertEqual(output.getvalue(), "漢\n")
        self.assertEqual(
            observation.getvalue().count(
                "[SpiderCam] Note: display coordinates use experimental width data;"
            ),
            1,
        )
        self.assertIn("terminal rendering may differ", observation.getvalue())

        legacy_observation = io.StringIO()
        self.assertEqual(
            execute(compile_source("[☕ = 0]\n[start]→[end]"), io.StringIO(),
                    observation=legacy_observation),
            0,
        )
        self.assertNotIn("display coordinates use experimental width data",
                         legacy_observation.getvalue())

    def test_display_cli_handles_long_indic_conjunct(self):
        conjunct = "क्" * 16383 + "क"
        source = f'[☕ = 0]\n[start]→[chirp("{conjunct}")]→[end]\n'
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "long-indic-conjunct.dso"
            path.write_text(source, encoding="utf-8")
            for command, expected_stdout in (("check", ""), ("run", conjunct + "\n")):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(CLI),
                        command,
                        str(path),
                        "--coordinate-mode",
                        "display",
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=environment,
                )
                self.assertEqual(
                    (result.returncode, result.stdout, result.stderr),
                    (0, expected_stdout, ""),
                )

    def test_display_connections_cannot_use_continuation_cells(self):
        class FixtureWidthData:
            def display_segments(self, text):
                return tuple(
                    (index, index + 1, 2 if character == "漢" else 1)
                    for index, character in enumerate(text)
                )

            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))

        valid_sources = (
            '[☕ = 0]\n[start]→[chirp("漢")]\n'
            + " " * 16 + "↓\n"
            + " " * 16 + "[end]",
            '[☕ = 0]\n'
            + " " * 8 + "[start]\n"
            + " " * 8 + "↓\n"
            + '[chirp("漢")]→[end]',
            '[☕ = 0]\n[chirp("漢")]→[end]\n'
            + " " * 8 + "↑\n"
            + " " * 8 + "[start]",
            '[☕ = 0]\n'
            + " " * 16 + "[end]\n"
            + " " * 16 + "↑\n"
            + '[start]→[chirp("漢")]',
        )
        invalid_sources = (
            (
                '[☕ = 0]\n[start]→[chirp("漢")]\n'
                + " " * 17 + "↓\n"
                + " " * 17 + "[end]",
                18,
                "line 2, display columns 17-18",
            ),
            (
                '[☕ = 0]\n'
                + " " * 9 + "[start]\n"
                + " " * 9 + "↓\n"
                + '[chirp("漢")]→[end]',
                10,
                "line 4, display columns 9-10",
            ),
            (
                '[☕ = 0]\n[chirp("漢")]→[end]\n'
                + " " * 9 + "↑\n"
                + " " * 9 + "[start]",
                10,
                "line 2, display columns 9-10",
            ),
            (
                '[☕ = 0]\n'
                + " " * 17 + "[end]\n"
                + " " * 17 + "↑\n"
                + '[start]→[chirp("漢")]',
                18,
                "line 4, display columns 17-18",
            ),
        )
        with patch("drunkspider.load_display_width_data", return_value=FixtureWidthData()):
            for source in valid_sources:
                program = compile_source(source, coordinate_mode="display")
                output = io.StringIO()
                execute(program, output)
                self.assertEqual(output.getvalue(), "漢\n")
            for source, _, _ in invalid_sources:
                with self.subTest(source=source), self.assertRaisesRegex(
                    CompileError, "continuation cell"
                ):
                    compile_source(source, coordinate_mode="display")
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "continuation.dso"
            for source, column, grapheme_range in (
                *((source, None, None) for source in valid_sources),
                *invalid_sources,
            ):
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ]
                        if no_context:
                            arguments.append("--no-source-context")
                        result = subprocess.run(
                            arguments,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                            env=environment,
                        )
                        if column is None:
                            expected_stdout = "" if command == "check" else "漢\n"
                            self.assertEqual(
                                (result.returncode, result.stdout, result.stderr),
                                (0, expected_stdout, ""),
                            )
                        else:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(f":3:{column}: error:", result.stderr)
                            assert grapheme_range is not None
                            self.assertIn(grapheme_range, result.stderr)
                            self.assertIn("continuation cell", result.stderr)
                            if no_context:
                                self.assertNotIn(" | ", result.stderr)
                            else:
                                self.assertIn("  3 | ", result.stderr)
                                self.assertIn(">>", result.stderr)

    def test_display_vertical_exit_uses_cluster_lead_cell(self):
        lead_cell = (
            "[☕ = 0]\n"
            + " " * 8 + "[start]\n"
            + " " * 8 + "↓\n"
            + '[chirp("漢")]\n'
            + " " * 8 + "↓\n"
            + " " * 8 + "[end]\n"
        )
        continuation_cell = (
            "[☕ = 0]\n"
            + " " * 8 + "[start]\n"
            + " " * 8 + "↓\n"
            + '[chirp("漢")]\n'
            + " " * 9 + "↓\n"
            + " " * 9 + "[end]\n"
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vertical-wide-exit.dso"
            for source, expected_status in ((lead_cell, 0), (continuation_cell, 2)):
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        args = [
                            sys.executable, str(CLI), command, str(path),
                            "--coordinate-mode", "display",
                        ]
                        if no_context:
                            args.append("--no-source-context")
                        result = subprocess.run(
                            args, cwd=ROOT, capture_output=True, text=True,
                            timeout=10, env=environment,
                        )
                        self.assertEqual(result.returncode, expected_status, result.stderr)
                        if expected_status == 0:
                            self.assertEqual(result.stdout, "" if command == "check" else "漢\n")
                            self.assertEqual(result.stderr, "")
                            continue
                        self.assertEqual(result.stdout, "")
                        self.assertIn(":5:10: error:", result.stderr)
                        self.assertIn("continuation cell", result.stderr)
                        self.assertIn("line 4, display columns 9-10", result.stderr)
                        if no_context:
                            self.assertNotIn("  5 |", result.stderr)
                        else:
                            self.assertIn("  5 |", result.stderr)
                            self.assertIn(">>", result.stderr)

    def test_display_rejects_continuation_cell_of_multi_codepoint_grapheme(self):
        valid_source = (
            '[☕ = 0]\n'
            + " " * 10 + "[start]\n"
            + " " * 10 + "↓\n"
            + '[chirp("漢🕷️")]→[end]'
        )
        invalid_source = (
            '[☕ = 0]\n'
            + " " * 11 + "[start]\n"
            + " " * 11 + "↓\n"
            + '[chirp("漢🕷️")]→[end]'
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "multi-codepoint-continuation.dso"
            for source, should_fail in (
                (valid_source, False),
                (invalid_source, True),
            ):
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ]
                        if no_context:
                            arguments.append("--no-source-context")
                        result = subprocess.run(
                            arguments,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                            env=environment,
                        )
                        if should_fail:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(":3:12: error:", result.stderr)
                            self.assertIn(
                                "line 4, display columns 11-12", result.stderr
                            )
                            self.assertIn("continuation cell", result.stderr)
                            if no_context:
                                self.assertNotIn(" | ", result.stderr)
                            else:
                                self.assertIn("  3 | ", result.stderr)
                                self.assertIn(">>", result.stderr)
                        else:
                            expected_stdout = "" if command == "check" else "漢🕷️\n"
                            self.assertEqual(
                                (result.returncode, result.stdout, result.stderr),
                                (0, expected_stdout, ""),
                            )

    def test_display_identifies_second_wide_grapheme_continuation(self):
        source = (
            "[☕ = 0]\n"
            "[start]\n"
            "↓\n"
            '[chirp("漢漢")]\n'
            + " " * 11 + "↓\n"
            + " " * 11 + "[end]"
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "second-wide-grapheme-continuation.dso"
            path.write_text(source, encoding="utf-8")
            for command in ("check", "run"):
                for no_context in (False, True):
                    arguments = [
                        sys.executable,
                        str(CLI),
                        command,
                        str(path),
                        "--coordinate-mode",
                        "display",
                    ]
                    if no_context:
                        arguments.append("--no-source-context")
                    result = subprocess.run(
                        arguments,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(":5:12: error:", result.stderr)
                    self.assertIn(
                        "line 4, display columns 11-12", result.stderr
                    )
                    self.assertIn("continuation cell", result.stderr)
                    if no_context:
                        self.assertNotIn(" | ", result.stderr)
                    else:
                        self.assertIn("  5 | ", result.stderr)
                        self.assertIn(">>", result.stderr)

    def test_display_vertical_comment_and_blank_rows_break_paths(self):
        cases = (
            ("direct", "[start]\n↓\n[end]", True),
            ("comment before arrow", "[start]\n// gap\n↓\n[end]", False),
            ("comment after arrow", "[start]\n↓\n  // gap\n[end]", False),
            ("blank before arrow", "[start]\n\n↓\n[end]", False),
            ("blank after arrow", "[start]\n↓\n\n[end]", False),
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vertical-row-gaps.dso"
            for name, map_source, should_connect in cases:
                path.write_text("[☕ = 0]\n" + map_source, encoding="utf-8")
                for command in ("check", "run"):
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                        env=environment,
                    )
                    with self.subTest(case=name, command=command):
                        if should_connect:
                            self.assertEqual(
                                (result.returncode, result.stdout, result.stderr),
                                (0, "", ""),
                            )
                        else:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertTrue(
                                "arrow must point into a box" in result.stderr
                                or "broken path" in result.stderr,
                                result.stderr,
                            )

    def test_display_equal_width_grapheme_boundaries_control_connections(self):
        sources = (
            (
                '[☕ = 0]\n'
                + " " * 9 + "[start]\n"
                + " " * 9 + "↓\n"
                + '[chirp("漢")]→[end]',
                True,
            ),
            (
                '[☕ = 0]\n'
                + " " * 9 + "[start]\n"
                + " " * 9 + "↓\n"
                + '[chirp("AB")]→[end]',
                False,
            ),
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equal-width-boundaries.dso"
            for source, should_fail in sources:
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ]
                        if no_context:
                            arguments.append("--no-source-context")
                        result = subprocess.run(
                            arguments,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                            env=environment,
                        )
                        if should_fail:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(":3:10: error:", result.stderr)
                            self.assertIn(
                                "line 4, display columns 9-10", result.stderr
                            )
                            self.assertIn("continuation cell", result.stderr)
                            if no_context:
                                self.assertNotIn(" | ", result.stderr)
                            else:
                                self.assertIn("  3 | ", result.stderr)
                                self.assertIn(">>", result.stderr)
                        else:
                            expected_stdout = "" if command == "check" else "AB\n"
                            self.assertEqual(
                                (result.returncode, result.stdout, result.stderr),
                                (0, expected_stdout, ""),
                            )

    def test_display_unicode_escape_layout_uses_source_spelling(self):
        sources = (
            (
                '[☕ = 0]\n'
                + " " * 8 + "[start]\n"
                + " " * 8 + "↓\n"
                + '[chirp("漢")]→[end]',
                False,
            ),
            (
                '[☕ = 0]\n'
                + " " * 9 + "[start]\n"
                + " " * 9 + "↓\n"
                + r'[chirp("\u{6F22}")]→[end]',
                False,
            ),
            (
                '[☕ = 0]\n'
                + " " * 9 + "[start]\n"
                + " " * 9 + "↓\n"
                + '[chirp("漢")]→[end]',
                True,
            ),
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unicode-escape-layout.dso"
            for source, should_fail in sources:
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ]
                        if no_context:
                            arguments.append("--no-source-context")
                        result = subprocess.run(
                            arguments,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                            env=environment,
                        )
                        if should_fail:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(":3:10: error:", result.stderr)
                            self.assertIn(
                                "line 4, display columns 9-10", result.stderr
                            )
                            self.assertIn("continuation cell", result.stderr)
                            if no_context:
                                self.assertNotIn(" | ", result.stderr)
                            else:
                                self.assertIn("  3 | ", result.stderr)
                                self.assertIn(">>", result.stderr)
                        else:
                            expected_stdout = "" if command == "check" else "漢\n"
                            self.assertEqual(
                                (result.returncode, result.stdout, result.stderr),
                                (0, expected_stdout, ""),
                            )

    def test_display_unknown_width_does_not_guess_later_continuation_cells(self):
        source = (
            '[☕ = 0]\n'
            + " " * 10 + "[start]\n"
            + " " * 10 + "↓\n"
            + '[chirp("🏴\U000e0067\U000e0062漢")]→[end]'
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unknown-width-before-grapheme.dso"
            path.write_text(source, encoding="utf-8")
            for command in ("check", "run"):
                for no_context in (False, True):
                    arguments = [
                        sys.executable,
                        str(CLI),
                        command,
                        str(path),
                        "--coordinate-mode",
                        "display",
                    ]
                    if no_context:
                        arguments.append("--no-source-context")
                    result = subprocess.run(
                        arguments,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(":4:1: error:", result.stderr)
                    self.assertIn(
                        "cannot determine display width for instruction box",
                        result.stderr,
                    )
                    self.assertIn("U+1F3F4 U+E0067 U+E0062", result.stderr)
                    self.assertNotIn("continuation cell", result.stderr)
                    self.assertNotIn("display columns", result.stderr)
                    if no_context:
                        self.assertNotIn(" | ", result.stderr)
                    else:
                        self.assertIn("  4 | ", result.stderr)
                        self.assertIn(">>", result.stderr)

    def test_display_unknown_width_and_independent_connections_report_in_source_order(self):
        unknown_box = '[chirp("🏴\U000e0067\U000e0062")]'
        sources = (
            (
                '[☕ = 0]\n[chirp("漢")]→[end]\n'
                + " " * 9 + "↑\n"
                + " " * 9 + "[start]\n"
                + unknown_box,
                (
                    (":3:10: error:", "continuation cell"),
                    (":5:1: error:", "cannot determine display width"),
                ),
            ),
            (
                f"[☕ = 0]\n{unknown_box}\n\n"
                + '[chirp("漢")]→[end]\n'
                + " " * 9 + "↑\n"
                + " " * 9 + "[start]",
                (
                    (":2:1: error:", "cannot determine display width"),
                    (":5:10: error:", "continuation cell"),
                ),
            ),
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "independent-display-diagnostics.dso"
            for source, expected_diagnostics in sources:
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                            sys.executable,
                            str(CLI),
                            command,
                            str(path),
                            "--coordinate-mode",
                            "display",
                        ]
                        if no_context:
                            arguments.append("--no-source-context")
                        result = subprocess.run(
                            arguments,
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                            env=environment,
                        )
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertEqual(result.stdout, "")
                        positions = []
                        for location, detail in expected_diagnostics:
                            self.assertIn(location, result.stderr)
                            self.assertIn(detail, result.stderr)
                            positions.append(result.stderr.index(location))
                        self.assertLess(positions[0], positions[1], result.stderr)
                        if no_context:
                            self.assertNotIn(" | ", result.stderr)
                        else:
                            for location, _ in expected_diagnostics:
                                source_row = location.split(":")[1]
                                self.assertIn(f"  {source_row} | ", result.stderr)
                            self.assertIn(">>", result.stderr)

    def test_display_unknown_width_keeps_unsafe_connections_fail_fast(self):
        unknown_box = '[chirp("🏴\U000e0067\U000e0062")]'
        map_prefix = (
            '[☕ = 0]\n[chirp("漢")]→[end]\n'
            + " " * 9 + "↑\n"
            + " " * 9 + "[start]"
        )
        sources = (
            map_prefix + "→\n" + unknown_box,
            map_prefix + "─\n" + unknown_box,
            map_prefix + "\n" + unknown_box + "→",
        )
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unsafe-independent-display-diagnostics.dso"
            for source in sources:
                path.write_text(source, encoding="utf-8")
                for command in ("check", "run"):
                    for no_context in (False, True):
                        arguments = [
                                sys.executable,
                                str(CLI),
                                command,
                                str(path),
                                "--coordinate-mode",
                                "display",
                        ]
                        if no_context:
                                arguments.append("--no-source-context")
                        result = subprocess.run(
                                arguments,
                                capture_output=True,
                                text=True,
                                timeout=5,
                                check=False,
                                env=environment,
                        )
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertEqual(result.stdout, "")
                        self.assertEqual(result.stderr.count("error:"), 1, result.stderr)
                        self.assertIn(":5:1: error:", result.stderr)
                        self.assertIn(
                                "cannot determine display width for instruction box",
                                result.stderr,
                        )
                        self.assertNotIn("continuation cell", result.stderr)
                        if no_context:
                                self.assertNotIn(" | ", result.stderr)
                        else:
                                self.assertIn("  5 | ", result.stderr)
                                self.assertIn(">>", result.stderr)

    def test_unknown_display_width_preserves_codepoints_without_source_context(self):
        source = '[☕ = 0]\n[start]→[chirp("🏴\U000e0067\U000e0062")]→[end]'

        class UnknownWidthData:
            def display_segments(self, text):
                if "🏴" in text:
                    raise ValueError("unsupported cluster")
                return tuple((index, index + 1, 1) for index in range(len(text)))

            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))

        with patch("drunkspider.load_display_width_data", return_value=UnknownWidthData()):
            with self.assertRaises(CompileError) as raised:
                compile_source(source, coordinate_mode="display")

        diagnostic = raised.exception.diagnostics[0]
        rendered = diagnostic.render(
            Path("source.dso"), source.splitlines(), source_context=False,
        )
        self.assertIn("2:9: error:", rendered)
        self.assertIn("U+1F3F4 U+E0067 U+E0062", rendered)
        self.assertNotIn("  2 | ", rendered)
        self.assertNotIn(">>", rendered)
        self.assertNotIn("source context omitted", rendered)

    def test_unknown_display_width_reports_only_typed_failed_cluster(self):
        source = '[☕ = 0]\n[start]→[chirp("漢A")]→[end]'
        reason = "unexpected East Asian Width: invalid"

        class FailedClusterError(ValueError):
            def __init__(self):
                super().__init__(reason)
                self.cluster = "A"
                self.reason = reason

        class UnknownWidthData:
            def display_segments(self, text):
                if "漢A" in text:
                    raise FailedClusterError()
                return tuple((index, index + 1, 1) for index in range(len(text)))

            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))

        with patch("drunkspider.load_display_width_data", return_value=UnknownWidthData()):
            with self.assertRaises(CompileError) as raised:
                compile_source(source, coordinate_mode="display")

        diagnostic = raised.exception.diagnostics[0]
        self.assertEqual((diagnostic.row, diagnostic.offset), (2, 9))
        self.assertEqual(
            diagnostic.message,
            "cannot determine display width for instruction box (U+0041): " + reason,
        )

    def test_unknown_display_width_codepoint_list_is_bounded_and_ordered(self):
        for count in (15, 16, 17):
            with self.subTest(count=count):
                points = "\u0301" * count
                expected = " ".join(["U+0301"] * min(count, 16))
                if count > 16:
                    expected += " ... (+1 more)"
                self.assertEqual(_format_codepoints(points), expected)
        self.assertEqual(
            _format_codepoints("\u0301\U0001f600\u0301"),
            "U+0301 U+1F600 U+0301",
        )

        source = '[☕ = 0]\n[start]→[chirp("' + "\ue000" * 10 + '")]→[end]'

        class UnknownWidthData:
            def display_segments(self, text):
                if "\ue000" in text:
                    raise ValueError("unsupported cluster")
                return tuple((index, index + 1, 1) for index in range(len(text)))

            def display_width(self, text):
                return sum(width for _, _, width in self.display_segments(text))

        with patch("drunkspider.load_display_width_data", return_value=UnknownWidthData()):
            with self.assertRaises(CompileError) as raised:
                compile_source(source, coordinate_mode="display")
        message = raised.exception.diagnostics[0].message
        expected_prefix = (
            "cannot determine display width for instruction box "
            "(U+005B U+0063 U+0068 U+0069 U+0072 U+0070 U+0028 U+0022 "
            + " ".join(["U+E000"] * 8)
            + " ... (+5 more)): unsupported cluster"
        )
        self.assertEqual(message, expected_prefix)

    def test_unknown_display_width_reports_unicode_category_reason(self):
        examples = (
            ("\u0378", "unassigned code point U+0378"),
            ("\ue000", "private-use code point U+E000"),
            ("\ufdd0", "noncharacter U+FDD0"),
            (
                "\u0378\ufe0f",
                "unassigned code point U+0378; undefined variation U+0378 U+FE0F",
            ),
        )
        for character, reason in examples:
            with self.subTest(reason=reason):
                source = f'[☕ = 0]\n[start]→[chirp("{character}")]→[end]'

                class UnknownWidthData:
                    def display_segments(self, text):
                        if character in text:
                            raise ValueError(reason)
                        return tuple((index, index + 1, 1) for index in range(len(text)))

                    def display_width(self, text):
                        return sum(width for _, _, width in self.display_segments(text))

                with patch("drunkspider.load_display_width_data", return_value=UnknownWidthData()):
                    with self.assertRaises(CompileError) as raised:
                        compile_source(source, coordinate_mode="display")
                diagnostic = raised.exception.diagnostics[0]
                self.assertEqual((diagnostic.row, diagnostic.offset), (2, 9))
                self.assertIn(reason, diagnostic.message)
                self.assertIn(
                    " ".join(f"U+{ord(char):04X}" for char in character),
                    diagnostic.message,
                )

    def test_coordinate_mode_cli_validation_and_legacy_default(self):
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        for arguments, expected_code, expected_message in (
            ([str(HELLO)], 0, ""),
            (["--coordinate-mode", "legacy", str(HELLO)], 0, ""),
            ([str(HELLO), "--coordinate-mode", "display"], 0, ""),
            (["--coordinate-mode"], 2, "expected one argument"),
            (["--coordinate-mode", "invalid", str(HELLO)], 2, "invalid choice"),
            (["--coordinate-mode", "legacy", "--coordinate-mode", "display", str(HELLO)],
             2, "may only be specified once"),
        ):
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(CLI), "check", *arguments],
                    input="", capture_output=True, text=True, check=False, timeout=5,
                    env=environment,
                )
                self.assertEqual((result.returncode, result.stdout), (expected_code, ""))
                if expected_message:
                    self.assertIn(expected_message, result.stderr)
                else:
                    self.assertEqual(result.stderr, "")

    def test_display_cli_uses_bundled_unicode_data_without_environment_override(self):
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        sample = ROOT / "examples" / "display-spider.dso"
        for command, expected_stdout in (("check", ""), ("run", "🕷️\n")):
            with self.subTest(command=command):
                result = subprocess.run(
                    [
                        sys.executable, str(CLI), command, str(sample),
                        "--coordinate-mode", "display",
                    ],
                    capture_output=True, text=True, check=False, timeout=5,
                    env=environment,
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, expected_stdout)
                self.assertEqual(result.stderr, "")

    def test_display_cli_reports_coordinates_with_bom_and_crlf(self):
        source = "\ufeff[☕ = 0]\r\n[start]→\ufe0f[chirp(\"ok\")]→[end]\r\n"
        environment = os.environ.copy()
        environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bom-crlf.dso"
            path.write_bytes(source.encode("utf-8"))
            for command in ("check", "run"):
                for context_args in ([], ["--no-source-context"]):
                    with self.subTest(command=command, context_args=context_args):
                        result = subprocess.run(
                            [
                                sys.executable, str(CLI), command, str(path),
                                "--coordinate-mode", "display", *context_args,
                            ],
                            capture_output=True, text=True, check=False, timeout=5,
                            env=environment,
                        )
                        self.assertEqual((result.returncode, result.stdout), (2, ""))
                        self.assertIn(f"{path}:2:8: error:", result.stderr)
                        self.assertIn("display column 8", result.stderr)
                        self.assertIn("undefined variation U+2192 U+FE0F", result.stderr)
                        if context_args:
                            self.assertNotIn("  2 | ", result.stderr)
                            self.assertNotIn(">>", result.stderr)
                            self.assertNotIn("source context omitted", result.stderr)

    def test_display_cli_uses_explicit_external_unicode_data_directory(self):
        sample = ROOT / "examples" / "display-spider.dso"
        bundled_data = ROOT.parent / "unicode-data" / "18.0.0"
        with tempfile.TemporaryDirectory() as temporary_directory:
            external_data = Path(temporary_directory) / "external-unicode-data"
            shutil.copytree(bundled_data, external_data)
            environment = os.environ.copy()
            environment["DRUNKSPIDER_UNICODE_DATA"] = str(external_data)

            for command, expected_stdout in (("check", ""), ("run", "🕷️\n")):
                with self.subTest(command=command):
                    result = subprocess.run(
                        [
                            sys.executable, str(CLI), command, str(sample),
                            "--coordinate-mode", "display",
                        ],
                        capture_output=True, text=True, check=False, timeout=5,
                        env=environment,
                    )
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, expected_stdout)
                    self.assertEqual(result.stderr, "")

    def test_bad_unicode_data_stops_display_but_not_legacy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            missing = root / "missing"
            corrupted = root / "corrupted"
            wrong_version = root / "wrong-version"
            read_failure = root / "not-a-directory"
            missing.mkdir()
            corrupted.mkdir()
            wrong_version.mkdir()
            (corrupted / "DerivedCoreProperties-18.0.0.txt").write_text(
                "not Unicode data\n", encoding="utf-8"
            )
            (wrong_version / "DerivedCoreProperties-17.0.0.txt").write_text(
                "old Unicode version\n", encoding="utf-8"
            )
            read_failure.write_text("not a directory\n", encoding="utf-8")

            for data_directory in (missing, corrupted, wrong_version, read_failure):
                environment = os.environ.copy()
                environment["DRUNKSPIDER_UNICODE_DATA"] = str(data_directory)
                for command in ("check", "run"):
                    with self.subTest(data_directory=data_directory.name, command=command):
                        display_result = subprocess.run(
                            [
                                sys.executable, str(CLI), command, str(HELLO),
                                "--coordinate-mode", "display",
                            ],
                            capture_output=True, text=True, timeout=5, check=False,
                            env=environment,
                        )
                        self.assertEqual(display_result.returncode, 2)
                        self.assertEqual(display_result.stdout, "")
                        self.assertIn(
                            "cannot load experimental Unicode 18.0 data",
                            display_result.stderr,
                        )

                        for coordinate_arguments in ([], ["--coordinate-mode", "legacy"]):
                            legacy_result = subprocess.run(
                                [
                                    sys.executable, str(CLI), command, str(HELLO),
                                    *coordinate_arguments,
                                ],
                                capture_output=True, text=True, timeout=5, check=False,
                                env=environment,
                            )
                            self.assertEqual(legacy_result.returncode, 0)
                            self.assertEqual(
                                legacy_result.stdout,
                                "Hello, World!\n" if command == "run" else "",
                            )
                            self.assertEqual(legacy_result.stderr, "")

            empty_environment = os.environ.copy()
            empty_environment["DRUNKSPIDER_UNICODE_DATA"] = ""
            for command in ("check", "run"):
                with self.subTest(data_directory="empty", command=command):
                    display_result = subprocess.run(
                        [
                            sys.executable, str(CLI), command, str(HELLO),
                            "--coordinate-mode", "display",
                        ],
                        capture_output=True, text=True, timeout=5, check=False,
                        env=empty_environment,
                    )
                    self.assertEqual(display_result.returncode, 2)
                    self.assertEqual(display_result.stdout, "")
                    self.assertIn(
                        "DRUNKSPIDER_UNICODE_DATA must name a non-empty",
                        display_result.stderr,
                    )

                    legacy_result = subprocess.run(
                        [sys.executable, str(CLI), command, str(HELLO)],
                        capture_output=True, text=True, timeout=5, check=False,
                        env=empty_environment,
                    )
                    self.assertEqual(legacy_result.returncode, 0)
                    self.assertEqual(
                        legacy_result.stdout,
                        "Hello, World!\n" if command == "run" else "",
                    )
                    self.assertEqual(legacy_result.stderr, "")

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
        self.assertIn(
            '   3 | ' + safe_display('  // 説明 [unknown] ↑ ─ "unterminated'),
            observation.getvalue(),
        )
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

    def test_for_loop_shadows_shared_variable_until_false_exit(self):
        prefix = "[start]→[web count = 9]→"
        header = "[for (count = 0; count < 3; count = count + 1)]"
        row = prefix + header + "─[true]→[chirp(count)]→[dummy = 9]┘"
        loop_column = len(prefix)
        corner_column = len(row) - 1
        source = "\n".join((
            "[☕ = 3]",
            " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
            " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(count)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "0\n1\n2\n9\n")
        exhausted = source.replace("[☕ = 3]", "[☕ = 0]")
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before for body"):
            execute(compile_source(exhausted), io.StringIO())
        no_iterations = source.replace("[☕ = 3]", "[☕ = 0]").replace(
            "count < 3", "count < 0",
        )
        output = io.StringIO()
        self.assertEqual(execute(compile_source(no_iterations), output), 0)
        self.assertEqual(output.getvalue(), "9\n")

    def test_for_loop_rejects_reassignment_and_out_of_scope_reads(self):
        prefix = "[start]→"
        header = "[for (index = 0; index < 0; index = index + 1)]"
        loop_column = len(prefix)

        def source_for(body_assignment: str, after_loop: str) -> str:
            row = prefix + header + "─[true]→[chirp(index)]→" + body_assignment + "┘"
            corner_column = len(row) - 1
            return "\n".join((
                "[☕ = 0]",
                " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
                " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
                row,
                " " * loop_column + "│",
                " " * loop_column + "[false]",
                " " * loop_column + "↓",
                " " * loop_column + after_loop,
            ))

        with self.assertRaisesRegex(CompileError, "cannot be reassigned in its body"):
            compile_source(source_for("[index = 9]", "[end]"))
        with self.assertRaisesRegex(CompileError, "out of scope after the loop"):
            compile_source(source_for("[dummy = 9]", "[chirp(index)]→[end]"))

    def test_experimental_for_header_accepts_builtin_value_calls(self):
        prefix = "[start]→[web total = 0]→"
        header = (
            '[for (count = toNumber("1"); count <= 2; '
            "count = toNumber(count + 1))]"
        )
        row = prefix + header + "─[true]→[chirp(count)]→[total = total + count]┘"
        loop_column = len(prefix)
        corner_column = len(row) - 1
        source = "\n".join((
            "[☕ = 2]",
            " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
            " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(total)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n2\n3\n")

    def test_experimental_for_header_calls_user_functions_once_per_phase(self):
        prefix = "[start]→[web calls = 0]→"
        header = "[for (index = next(); index <= 1; index = next())]"
        row = prefix + header + "─[true]→[chirp(index)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function next() returns",
            "[function start]→[web calls = calls + 1]→[return calls]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n2\n")

        with self.assertRaises(CompileError):
            compile_source(source)

    def test_experimental_for_header_calls_functions_inside_addition(self):
        prefix = "[start]→[web calls = 0]→"
        header = "[for (index = next() + 1; index <= 2; index = next() + 1)]"
        row = prefix + header + "─[true]→[chirp(index)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function next() returns",
            "[function start]→[web calls = calls + 1]→[return calls]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "2\n2\n")

    def test_experimental_for_header_calls_functions_inside_builtin_arguments(self):
        prefix = "[start]→[web calls = 0]→"
        header = (
            "[for (i = length(nextText()); i < 3; "
            "i = length(nextText()) + i)]"
        )
        row = prefix + header + "─[true]→[chirp(i)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 2]",
            "function nextText() returns",
            "[function start]→[web calls = calls + 1]→[return \"x\"]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n2\n3\n")

    def test_experimental_for_header_calls_nested_user_functions_once(self):
        prefix = "[start]→[web calls = 0]→[web steps = 0]→"
        header = "[for (i = outer(inner()); i < 3; i = outer(inner()))]"
        row = prefix + header + "─[true]→[chirp(i)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 2]",
            "function inner() returns",
            "[function start]→[web calls = calls + 1]→[web steps = steps + 1]→[return steps]",
            "function outer(value) returns",
            "[function start]→[web calls = calls + 1]→[return value]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n2\n6\n")

    def test_experimental_for_condition_function_preserves_loop_control(self):
        prefix = "[start]→[web calls = 0]→"
        header = "[for (i = 0; continueUntil(i); i = i + 1)]"
        row = prefix + header + "─[true]→[chirp(i)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 2]",
            "function continueUntil(value) returns",
            "[function start]→[web calls = calls + 1]→[return value < 2]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n")

        break_source = source.replace("[continue]", "[break]")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(break_source, experimental_functions=True), output),
            1,
        )
        self.assertEqual(output.getvalue(), "0\n1\n")

    def test_experimental_for_condition_predicate_resumes_function_once(self):
        source = (
            Path(__file__).parent / "examples" / "for_predicate_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n2\n")

    def test_experimental_for_comparison_condition_short_circuits_function_once(self):
        source = (
            Path(__file__).parent / "examples" / "for_comparison_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n2\n")

    def test_experimental_for_logical_condition_short_circuits_function_once(self):
        source = (
            Path(__file__).parent / "examples" / "for_logical_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n2\n")

    def test_experimental_for_logical_or_condition_resumes_only_when_needed(self):
        source = (
            Path(__file__).parent / "examples" / "for_logical_or_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n1\n")

    def test_experimental_for_mixed_logic_condition_resumes_and_short_circuits(self):
        source = (
            Path(__file__).parent / "examples" / "for_mixed_logic_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n2\n1\n")

    def test_experimental_for_negated_function_condition_resumes_once(self):
        source = (
            Path(__file__).parent / "examples" / "for_negated_function_condition.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n")

    def test_experimental_for_false_function_condition_needs_no_caffeine(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_false_function_condition_no_caffeine.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_for_true_function_condition_fails_after_side_effect_without_caffeine(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_true_function_condition_no_caffeine.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before for body"):
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_for_non_boolean_condition_error_precedes_caffeine_exhaustion(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_non_boolean_function_condition_no_caffeine.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_for_update_function_runs_before_caffeine_check(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_update_function_before_caffeine_error.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before for body"):
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n2\n2\n")

    def test_experimental_for_initializer_function_runs_before_zero_caffeine_check(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_initializer_function_no_caffeine.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n1\n")

    def test_experimental_for_initializer_function_effect_precedes_caffeine_error(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_initializer_function_before_caffeine_error.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before for body"):
            execute(compile_source(source, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_experimental_for_break_skips_update_function_and_next_caffeine(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_break_skips_update_function.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n")

    def test_experimental_for_break_restores_shadowed_shared_variable(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_break_restores_shared_variable.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "99\n")

    def test_experimental_for_condition_function_receives_loop_variable(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_condition_function_loop_variable_argument.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n")

    def test_experimental_for_condition_function_evaluates_nested_argument_calls_once(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_condition_nested_function_arguments.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n3\n")

    def test_experimental_for_condition_function_evaluates_default_calls_each_time(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_condition_function_default_arguments.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n3\n")

    def test_experimental_for_condition_explicit_argument_skips_default_call(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_condition_explicit_argument_skips_default.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n0\n3\n3\n")

    def test_experimental_for_condition_and_update_functions_receive_current_value(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_condition_update_function_arguments.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n1\n3\n2\n")

    def test_experimental_nested_for_break_and_continue_target_the_active_outer_loop(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_nested_break_update_scope.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "0\n0\n2\n")

    def test_experimental_nested_for_continue_runs_inner_update_before_outer(self):
        source = (
            Path(__file__).parent
            / "examples"
            / "for_nested_continue_update_scope.dso"
        ).read_text(encoding="utf-8")
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "2\n4\n2\n4\n")

    def test_experimental_for_header_resumes_logical_function_calls_once(self):
        prefix = "[start]→[web calls = 0]→"
        header = (
            "[for (flag = (false) || (nextFlag()); flag; "
            "flag = (false) || (nextFlag()))]"
        )
        row = prefix + header + "─[true]→[chirp(flag)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function nextFlag() returns",
            "[function start]→[web calls = calls + 1]→[return calls == 1]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n2\n")

        short_circuit_source = source.replace(
            header,
            "[for (flag = (true) || (nextFlag()); flag; "
            "flag = (true) && (false))]",
        )
        output = io.StringIO()
        self.assertEqual(
            execute(
                compile_source(short_circuit_source, experimental_functions=True),
                output,
            ),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n0\n")

        invalid_return_source = source.replace(
            "[return calls == 1]", "[return calls]",
        )
        with self.assertRaisesRegex(RuntimeError_, "condition requires a boolean value"):
            execute(
                compile_source(invalid_return_source, experimental_functions=True),
                io.StringIO(),
            )

        for invalid_call_source in (
            source.replace("(nextFlag())", "(missingFlag())"),
            source.replace("(nextFlag())", "(nextFlag(true))"),
        ):
            with self.subTest(source=invalid_call_source):
                with self.assertRaises(CompileError):
                    compile_source(invalid_call_source, experimental_functions=True)

    def test_experimental_for_header_resumes_comparison_function_calls_once(self):
        prefix = "[start]→[web calls = 0]→"
        header = (
            "[for (flag = nextValue() == 1; flag; "
            "flag = nextValue() == nextValue())]"
        )
        row = prefix + header + "─[true]→[chirp(flag)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function nextValue() returns",
            "[function start]→[web calls = calls + 1]→[return calls]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n3\n")

        short_circuit_source = source.replace("[☕ = 1]", "[☕ = 0]").replace(
            header,
            "[for (flag = nextValue() == 0 == nextValue(); flag; "
            "flag = calls == 0)]",
        )
        output = io.StringIO()
        self.assertEqual(
            execute(
                compile_source(short_circuit_source, experimental_functions=True),
                output,
            ),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n")

        for invalid_call_source in (
            source.replace("nextValue() == 1", "missingValue() == 1"),
            source.replace("nextValue() == 1", "nextValue(true) == 1"),
        ):
            with self.subTest(source=invalid_call_source):
                with self.assertRaises(CompileError):
                    compile_source(invalid_call_source, experimental_functions=True)
        with self.assertRaisesRegex(
            CompileError, "for initialization cannot read its loop variable flag",
        ):
            compile_source(
                source.replace("nextValue() == 1", "nextValue() == flag", 1),
                experimental_functions=True,
            )
        with self.assertRaises(CompileError):
            compile_source(source)

    def test_experimental_for_header_accepts_comparison_assignments(self):
        prefix = "[start]→[calls = 0]→"
        header = "[for (flag = calls == 0; flag; flag = calls == 1)]"
        row = prefix + header + "─[true]→[chirp(flag)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n0\n")

    def test_experimental_for_header_combines_comparison_and_boolean_calls(self):
        prefix = "[start]→[web calls = 0]→"
        header = (
            "[for (flag = (nextNumber() == 1) && (isEnabled()); flag; "
            "flag = (false) || (nextNumber() == 4))]"
        )
        row = prefix + header + "─[true]→[chirp(flag)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function nextNumber() returns",
            "[function start]→[web calls = calls + 1]→[return calls]",
            "function isEnabled() returns",
            "[function start]→[web calls = calls + 1]→[return true]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(calls)]→[end]",
        ))

        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n3\n")

    def test_experimental_for_header_accepts_logical_assignments(self):
        prefix = "[start]→"
        header = (
            "[for (flag = (true) || (false); flag; "
            "flag = (false) && (flag))]"
        )
        row = prefix + header + "─[true]→[chirp(flag)]→[continue]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "true\n")

        false_source = source.replace("[☕ = 1]", "[☕ = 0]").replace(
            "(true) || (false)", "(false) && (true)",
        )
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(false_source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "")

    def test_each_loop_snapshots_once_and_restores_shadowed_shared_variable(self):
        prefix = "[start]→[web item = 99]→[web items = [1, 2]]→"
        header = "[each item in items]"
        body = "─[true]→[push(items, 3)]→[chirp(item)]→[dummy = 0]┘"
        row = prefix + header + body
        loop_column = len(prefix)
        corner_column = len(row) - 1
        source = "\n".join((
            "[☕ = 2]",
            " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
            " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(item)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "1\n2\n99\n")

        exhausted = source.replace("[☕ = 2]", "[☕ = 1]")
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "caffeine exhausted before each body"):
            execute(compile_source(exhausted, experimental_functions=True), output)
        self.assertEqual(output.getvalue(), "1\n")

    def test_each_loop_evaluates_function_expression_before_iteration(self):
        prefix = "[start]→"
        header = "[each item in getItems()]"
        body = "─[true]→[chirp(item)]→[end]"
        row = prefix + header + body
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            "function getItems() returns",
            "[function start]→[return [4, 5]]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "4\n")

    def test_each_loop_empty_and_non_list_targets(self):
        prefix = "[start]→[web item = 99]→"
        header = "[each item in []]"
        row = prefix + header + "─[true]→[chirp(item)]┘"
        loop_column = len(prefix)
        corner_column = len(row) - 1
        source = "\n".join((
            "[☕ = 0]",
            " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
            " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(item)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "99\n")

        invalid_target = source.replace("item in []", "item in 10")
        with self.assertRaisesRegex(RuntimeError_, "each target must be a list"):
            execute(compile_source(invalid_target, experimental_functions=True), io.StringIO())

    def test_each_loop_rejects_reassignment_and_out_of_scope_reads(self):
        prefix = "[start]→"
        header = "[each item in [1]]"
        loop_column = len(prefix)

        def source_for(
            body_assignment: str, after_loop: str, body_value: str = "item",
        ) -> str:
            row = prefix + header + f"─[true]→[chirp({body_value})]→" + body_assignment + "┘"
            corner_column = len(row) - 1
            return "\n".join((
                "[☕ = 1]",
                " " * loop_column + "┌" + "─" * (corner_column - loop_column - 1) + "┐",
                " " * loop_column + "↓" + " " * (corner_column - loop_column - 1) + "│",
                row,
                " " * loop_column + "│",
                " " * loop_column + "[false]",
                " " * loop_column + "↓",
                " " * loop_column + after_loop,
            ))

        with self.assertRaisesRegex(CompileError, "cannot be reassigned in its body"):
            compile_source(
                source_for("[item = 9]", "[end]"),
                experimental_functions=True,
            )
        with self.assertRaisesRegex(CompileError, "out of scope after the loop"):
            compile_source(
                source_for("[dummy = 9]", "[chirp(item)]→[end]"),
                experimental_functions=True,
            )
        shared_read = source_for("[dummy = 9]", "[end]", "web item")
        with self.assertRaisesRegex(
            CompileError, "cannot be accessed as a shared variable in its body",
        ):
            compile_source(shared_read, experimental_functions=True)

    def test_each_loop_requires_experimental_functions(self):
        with self.assertRaisesRegex(CompileError, "each requires --experimental-functions"):
            compile_source("[☕ = 0]\n[start]→[each item in []]─[false]→[end]")

    def test_break_exits_while_without_an_extra_caffeine_charge(self):
        prefix = "[start]→"
        header = "[while (true)]"
        row = prefix + header + "─[true]→[break]"
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 1]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(7)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "7\n")

        with self.assertRaisesRegex(CompileError, "break is only valid inside a loop"):
            compile_source("[☕ = 0]\n[start]→[break]\n[end]")
        with self.assertRaisesRegex(CompileError, "continue is only valid inside a loop"):
            compile_source("[☕ = 0]\n[start]→[continue]\n[end]")

    def test_break_restores_for_and_each_loop_variables(self):
        cases = (
            (
                "[start]→[web index = 99]→",
                "[for (index = 0; index < 5; index = index + 1)]",
                "[chirp(index)]→[end]",
                False,
            ),
            (
                "[start]→[web item = 99]→",
                "[each item in [1, 2]]",
                "[chirp(item)]→[end]",
                True,
            ),
        )
        for prefix, header, after_loop, experimental in cases:
            with self.subTest(header=header):
                row = prefix + header + "─[true]→[break]"
                loop_column = len(prefix)
                source = "\n".join((
                    "[☕ = 1]",
                    row,
                    " " * loop_column + "│",
                    " " * loop_column + "[false]",
                    " " * loop_column + "↓",
                    " " * loop_column + after_loop,
                ))
                output = io.StringIO()
                program = compile_source(source, experimental_functions=experimental)
                self.assertEqual(execute(program, output), 0)
                self.assertEqual(output.getvalue(), "99\n")

    def test_continue_rechecks_while_and_runs_for_update(self):
        cases = (
            (
                "[☕ = 3]",
                "[start]→[web count = 0]→",
                "[while (count < 3)]",
                "─[true]→[count = count + 1]→[continue]",
                "count",
                "3\n",
            ),
            (
                "[☕ = 3]",
                "[start]→[web count = 0]→",
                "[for (index = 0; index < 3; index = index + 1)]",
                "─[true]→[count = count + 1]→[continue]",
                "count",
                "3\n",
            ),
        )
        for caffeine, prefix, header, body, output_value, expected in cases:
            with self.subTest(header=header):
                row = prefix + header + body
                loop_column = len(prefix)
                source = "\n".join((
                    caffeine,
                    row,
                    " " * loop_column + "│",
                    " " * loop_column + "[false]",
                    " " * loop_column + "↓",
                    " " * loop_column + f"[chirp({output_value})]→[end]",
                ))
                output = io.StringIO()
                self.assertEqual(execute(compile_source(source), output), 0)
                self.assertEqual(output.getvalue(), expected)

    def test_continue_advances_each_snapshot_and_consumes_per_body(self):
        prefix = "[start]→[web total = 0]→"
        header = "[each item in [1, 2]]"
        body = "─[true]→[total = total + item]→[continue]"
        row = prefix + header + body
        loop_column = len(prefix)
        source = "\n".join((
            "[☕ = 2]",
            row,
            " " * loop_column + "│",
            " " * loop_column + "[false]",
            " " * loop_column + "↓",
            " " * loop_column + "[chirp(total)]→[end]",
        ))
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "3\n")

    def test_nested_break_and_continue_target_the_innermost_active_loop(self):
        prefix = "[start]→[web outer = 0]→"
        outer_header = "[while (outer < 1)]"
        inner_prefix = prefix + outer_header + "─[true]→"
        inner_header = "[while (true)]"
        inner_column = len(inner_prefix)
        row = inner_prefix + inner_header + "─[true]→[break]"
        source = "\n".join((
            "[☕ = 2]",
            row,
            " " * len(prefix) + "│" + " " * (inner_column - len(prefix) - 1) + "│",
            " " * len(prefix) + "[false]"
            + " " * (inner_column - len(prefix) - len("[false]")) + "[false]",
            " " * len(prefix) + "↓" + " " * (inner_column - len(prefix) - 1) + "↓",
            " " * len(prefix) + "[chirp(outer)]→[end]"
            + " " * (inner_column - len(prefix) - len("[chirp(outer)]→[end]"))
            + "[outer = outer + 1]→[continue]",
        ))
        output = io.StringIO()
        self.assertEqual(execute(compile_source(source), output), 0)
        self.assertEqual(output.getvalue(), "1\n")

    def test_function_loop_break_uses_its_own_control_scope(self):
        source = (
            "[☕ = 1]\n"
            "function finish() returns\n"
            "[function start]→[while (true)]─[true]→[break]\n"
            "                 │\n"
            "                 [false]\n"
            "                 ↓\n"
            "                 [return 4]\n"
            "[start]→[chirp(finish())]→[end]"
        )
        output = io.StringIO()
        self.assertEqual(
            execute(compile_source(source, experimental_functions=True), output),
            0,
        )
        self.assertEqual(output.getvalue(), "4\n")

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
            ("[start]→[chirpp(1)]→[end]", 10, "unsupported or invalid box", "[start]→[>>c<<hirpp(1)]"),
            (
                "[start]→[chirp(0)→[end]",
                9,
                "expected an instruction box",
                "[start]→>>[<<chirp(0)→[end]",
            ),
            ("[start]→[end] x", 15, "unsupported map character", "[start]→[end] >>x<<"),
        )
        for code, offset, message, marker in cases:
            with self.subTest(code=code), self.assertRaises(CompileError) as caught:
                compile_source("[☕ = 10]\n" + code)
            problem = caught.exception.diagnostics[0]
            self.assertEqual((problem.row, problem.offset), (2, offset))
            self.assertIn(message, problem.message)
            rendered = problem.render(Path("test.dso"), ["[☕ = 10]", code])
            self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
            self.assertIn(marker, _legacy_view(rendered))
            self.assertIn("code-point offset, not display cells", rendered)

    def test_unterminated_string_diagnostic_points_to_opening_quote(self):
        code = '[start]→[chirp("線")]→[chirp("not closed)]→[end]'
        quote_index = code.rindex('"')
        offset = quote_index + 1
        marked = code[:quote_index] + '>>"<<' + code[quote_index + 1:]
        for coordinate_mode in ("legacy", "display"):
            with self.subTest(coordinate_mode=coordinate_mode):
                with self.assertRaises(CompileError) as caught:
                    compile_source(
                        "[☕ = 10]\n" + code,
                        coordinate_mode=coordinate_mode,
                    )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertEqual(problem.message, "expected an instruction box")
                rendered = problem.render(
                    Path("test.dso"), ["[☕ = 10]", code],
                )
                self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                self.assertIn(marked, _legacy_view(rendered))
                self.assertIn("code-point offset, not display cells", rendered)

    def test_nested_box_diagnostic_points_to_inner_opening_bracket(self):
        code = '[start]→[chirp("線")]→[web x = 1[2]]→[end]'
        bracket_index = code.index("[2]")
        offset = bracket_index + 1
        marked = code[:bracket_index] + ">>[<<" + code[bracket_index + 1:]
        for coordinate_mode in ("legacy", "display"):
            with self.subTest(coordinate_mode=coordinate_mode):
                with self.assertRaises(CompileError) as caught:
                    compile_source(
                        "[☕ = 10]\n" + code,
                        coordinate_mode=coordinate_mode,
                    )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertEqual(problem.message, "expected an instruction box")
                rendered = problem.render(
                    Path("test.dso"), ["[☕ = 10]", code],
                )
                self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                self.assertIn(marked, _legacy_view(rendered))
                self.assertIn("code-point offset, not display cells", rendered)
                compile_source(
                    '[☕ = 10]\n[start]→[chirp("[2]")]→[end]',
                    coordinate_mode=coordinate_mode,
                )

    def test_stray_closing_bracket_has_specific_diagnostic(self):
        code = "[start] → [end] ]"
        bracket_index = code.rindex("]")
        offset = bracket_index + 1
        marked = code[:bracket_index] + ">>]<<" + code[bracket_index + 1:]
        for coordinate_mode in ("legacy", "display"):
            with self.subTest(coordinate_mode=coordinate_mode):
                with self.assertRaises(CompileError) as caught:
                    compile_source(
                        "[☕ = 10]\n" + code,
                        coordinate_mode=coordinate_mode,
                    )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertEqual(problem.message, "unexpected closing bracket ']'")
                self.assertEqual(problem.hint, "Remove the unmatched closing bracket.")
                rendered = problem.render(
                    Path("test.dso"), ["[☕ = 10]", code],
                )
                self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                self.assertIn(marked, _legacy_view(rendered))
                compile_source(
                    '[☕ = 10]\n[start]→[chirp("]")]→[end]',
                    coordinate_mode=coordinate_mode,
                )

    def test_stray_closing_parenthesis_has_specific_diagnostic(self):
        code = "[start] → [end] )"
        offset = len(code)
        marked = code[:-1] + ">>)<<"
        for coordinate_mode in ("legacy", "display"):
            with self.subTest(coordinate_mode=coordinate_mode):
                with self.assertRaises(CompileError) as caught:
                    compile_source(
                        "[☕ = 10]\n" + code,
                        coordinate_mode=coordinate_mode,
                    )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertEqual(problem.message, "unexpected closing parenthesis ')'")
                self.assertEqual(
                    problem.hint,
                    "Remove the unmatched closing parenthesis.",
                )
                rendered = problem.render(
                    Path("test.dso"), ["[☕ = 10]", code],
                )
                self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                self.assertIn(marked, _legacy_view(rendered))
                compile_source(
                    '[☕ = 10]\n[start]→[chirp(")") ]→[end]',
                    coordinate_mode=coordinate_mode,
                )

    def test_single_quote_diagnostic_suggests_double_quotes(self):
        code = "[start] → [end] '"
        offset = len(code)
        marked = code[:-1] + ">>'<<"
        for coordinate_mode in ("legacy", "display"):
            with self.subTest(coordinate_mode=coordinate_mode):
                with self.assertRaises(CompileError) as caught:
                    compile_source(
                        "[☕ = 10]\n" + code,
                        coordinate_mode=coordinate_mode,
                    )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertEqual(
                    problem.message,
                    "single quotes are not string delimiters",
                )
                self.assertEqual(
                    problem.hint,
                    "Use double quotes for string literals.",
                )
                rendered = problem.render(
                    Path("test.dso"), ["[☕ = 10]", code],
                )
                self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                self.assertIn(marked, _legacy_view(rendered))
                compile_source(
                    "[☕ = 10]\n[start]→[chirp(\"it's\")]→[end]",
                    coordinate_mode=coordinate_mode,
                )

    def test_map_closing_and_quote_diagnostics_reach_python_cli(self):
        examples = (
            (
                "[start] → [end] ]",
                "unexpected closing bracket ']'",
                "Remove the unmatched closing bracket.",
            ),
            (
                "[start] → [end] )",
                "unexpected closing parenthesis ')'",
                "Remove the unmatched closing parenthesis.",
            ),
            (
                "[start] → [end] '",
                "single quotes are not string delimiters",
                "Use double quotes for string literals.",
            ),
            (
                '[start] → [chirp("線")] → [end] "',
                "string literals must be inside an instruction box",
                "Move the string literal inside a supported instruction box.",
            ),
            (
                '[start]→[chirp("線")]→[end] xyz',
                'unsupported map text "xyz"',
                "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
            ),
            (
                '[start]→[chirp("線")]→[end] xyz)',
                'unsupported map text "xyz"',
                "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
            ),
            (
                '[start]→[chirp("線")]→[end] xyz// comment',
                'unsupported map text "xyz"',
                "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
            ),
            (
                '[start]→[chirp("e\u0301")]→[end] xyz)',
                'unsupported map text "xyz"',
                "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map-diagnostic.dso"
            for code, message, hint in examples:
                path.write_text(
                    "[☕ = 10]\n\n" + code + "\n",
                    encoding="utf-8",
                )
                marker_index = code.index("xyz") if "xyz" in code else len(code) - 1
                offset = marker_index + 1
                marked = (
                    code[:marker_index]
                    + ">>"
                    + code[marker_index]
                    + "<<"
                    + code[marker_index + 1:]
                )
                for coordinate_mode in ("legacy", "display"):
                    for command in ("check", "run"):
                        with self.subTest(
                            code=code,
                            coordinate_mode=coordinate_mode,
                            command=command,
                        ):
                            result = subprocess.run(
                                [
                                    sys.executable,
                                    str(CLI),
                                    command,
                                    str(path),
                                    "--coordinate-mode",
                                    coordinate_mode,
                                ],
                                capture_output=True,
                                text=True,
                                timeout=5,
                                check=False,
                            )
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(
                                f"{path}:3:{offset}: error: {message}",
                                result.stderr,
                            )
                            self.assertIn(f"  3 | {marked}", result.stderr)
                            self.assertIn(f"  hint: {hint}", result.stderr)

            path.write_text(
                "[☕ = 10]\n\n[start]→[chirp(\"it's\")]→[end]\n",
                encoding="utf-8",
            )
            for coordinate_mode in ("legacy", "display"):
                with self.subTest(
                    code="quoted apostrophe",
                    coordinate_mode=coordinate_mode,
                ):
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(CLI),
                            "run",
                            str(path),
                            "--coordinate-mode",
                            coordinate_mode,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr),
                        (0, "it's\n", ""),
                    )

    def test_invalid_string_escape_diagnostic_points_to_backslash(self):
        cases = (
            (
                r'[start]→[chirp("線")]→[chirp("漢\q")]→[end]',
                "unsupported escape",
            ),
            (
                r'[start]→[chirp("線")]→[chirp("\u{}")]→[end]',
                "invalid Unicode escape",
            ),
            (
                r'[start]→[chirp("線")]→[chirp("\u{D800}")]→[end]',
                "Unicode escape is not a scalar value",
            ),
        )
        for coordinate_mode in ("legacy", "display"):
            for code, message in cases:
                with self.subTest(code=code, coordinate_mode=coordinate_mode):
                    with self.assertRaises(CompileError) as caught:
                        compile_source(
                            "[☕ = 10]\n" + code,
                            coordinate_mode=coordinate_mode,
                        )
                    slash_index = code.index("\\")
                    offset = slash_index + 1
                    problem = caught.exception.diagnostics[0]
                    self.assertEqual((problem.row, problem.offset), (2, offset))
                    self.assertIn(message, problem.message)
                    marked = (
                        code[:slash_index]
                        + ">>\\<<"
                        + code[slash_index + 1:]
                    )
                    rendered = problem.render(
                        Path("test.dso"), ["[☕ = 10]", code],
                    )
                    self.assertIn(f"test.dso:2:{offset}: error:", _legacy_view(rendered))
                    self.assertIn(marked, _legacy_view(rendered))
                    self.assertIn("code-point offset, not display cells", rendered)

    def test_combining_marks_do_not_extend_syntax_tokens(self):
        cases = (
            ("[\u0301start]→[chirp(\"ok\")]→[end]", 1, "unsupported or invalid box"),
            ("[start]\u0301→[chirp(\"ok\")]→[end]", 8, "unsupported map character"),
            ("[start]→[value=\u03011]→[chirp(\"ok\")]→[end]", 9, "unsupported or invalid box"),
            ("[start]→\u0301[chirp(\"ok\")]→[end]", 9, "unsupported map character"),
            ("[start]→[chirp(\"漢\")]\u0301→[end]", 21, "unsupported map character"),
        )
        for coordinate_mode in ("legacy", "display"):
            for code, offset, message in cases:
                with self.subTest(code=code, coordinate_mode=coordinate_mode):
                    with self.assertRaises(CompileError) as caught:
                        compile_source(
                            "[☕ = 10]\n" + code,
                            coordinate_mode=coordinate_mode,
                        )
                problem = caught.exception.diagnostics[0]
                self.assertEqual((problem.row, problem.offset), (2, offset))
                self.assertIn(message, problem.message)

        compile_source(
            '[☕ = 10]\n[start]→[chirp("\u0301ok")]→[end]',
            coordinate_mode="display",
        )

    def test_variation_selectors_do_not_extend_syntax_tokens(self):
        base_map = '[start]→[🕸 count = 0]→[chirp(count)]→[end]'
        cases = (
            ("[☕︎ = 10]\n" + base_map, "expected [☕ = integer] declaration"),
            ("[☕️ = 10]\n" + base_map, "expected [☕ = integer] declaration"),
            (
                '[☕ = 10]\n[start]→[🕸︎ count = 0]→[chirp(count)]→[end]',
                "unsupported or invalid box",
            ),
            (
                '[☕ = 10]\n[start]→[🕸️ count = 0]→[chirp(count)]→[end]',
                "unsupported or invalid box",
            ),
        )
        for coordinate_mode in ("legacy", "display"):
            compile_source("[☕ = 10]\n" + base_map, coordinate_mode=coordinate_mode)
            for source, message in cases:
                with self.subTest(source=source, coordinate_mode=coordinate_mode):
                    with self.assertRaises(CompileError) as caught:
                        compile_source(source, coordinate_mode=coordinate_mode)
                    self.assertIn(message, str(caught.exception))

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

    def test_display_road_variation_selector_reports_combined_reasons(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "road-variation.dso"
            environment = os.environ.copy()
            environment.pop("DRUNKSPIDER_UNICODE_DATA", None)
            for arrow in "→←↓↑":
                for selector in ("\ufe0e", "\ufe0f"):
                    points = f"U+{ord(arrow):04X} U+{ord(selector):04X}"
                    line = f'[start]{arrow}{selector}[chirp("ok")]→[end]'
                    path.write_text(f"[☕ = 0]\n{line}\n", encoding="utf-8")
                    for command in ("check", "run"):
                        for no_context in (False, True):
                            args = [
                                sys.executable, str(CLI), command, str(path),
                                "--coordinate-mode", "display",
                            ]
                            if no_context:
                                args.append("--no-source-context")
                            result = subprocess.run(
                                args, cwd=ROOT, capture_output=True, text=True,
                                timeout=10, env=environment,
                            )
                            stderr = result.stderr
                            self.assertEqual(result.returncode, 2, stderr)
                            self.assertEqual(result.stdout, "")
                            self.assertIn(":2:8: error:", stderr)
                            self.assertIn(
                                "road symbols must be standalone grapheme clusters; "
                                f"display column 8; sequence {points}; undefined variation {points}",
                                stderr,
                            )
                            self.assertIn(
                                "Use a standalone road symbol without a variation selector.",
                                stderr,
                            )
                            if no_context:
                                self.assertNotIn("  2 |", stderr)
                                self.assertNotIn(">>", stderr)
                            else:
                                self.assertIn(f">>{arrow}<<{selector}", stderr)

                    legacy = subprocess.run(
                        [
                            sys.executable, str(CLI), "check", str(path),
                            "--coordinate-mode", "legacy",
                        ],
                        cwd=ROOT, capture_output=True, text=True, timeout=10,
                        env=environment,
                    )
                    self.assertEqual(legacy.returncode, 2, legacy.stderr)
                    self.assertIn("unsupported map character", legacy.stderr)
                    self.assertNotIn("road symbols must be standalone", legacy.stderr)

            wide_line = '[start]→[chirp("漢")]→\ufe0f[chirp("ok")]→[end]'
            path.write_text(f"[☕ = 0]\n{wide_line}\n", encoding="utf-8")
            for no_context in (False, True):
                args = [
                    sys.executable, str(CLI), "check", str(path),
                    "--coordinate-mode", "display",
                ]
                if no_context:
                    args.append("--no-source-context")
                result = subprocess.run(
                    args, cwd=ROOT, capture_output=True, text=True,
                    timeout=10, env=environment,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(":2:21: error:", result.stderr)
                self.assertIn("display column 22", result.stderr)
                self.assertIn("sequence U+2192 U+FE0F", result.stderr)
                if no_context:
                    self.assertNotIn("  2 |", result.stderr)

            string_line = '[start]→[chirp("↓\ufe0f")]→[end]'
            path.write_text(f"[☕ = 0]\n{string_line}\n", encoding="utf-8")
            for mode in ("legacy", "display"):
                result = subprocess.run(
                    [
                        sys.executable, str(CLI), "check", str(path),
                        "--coordinate-mode", mode,
                    ],
                    cwd=ROOT, capture_output=True, text=True, timeout=10,
                    env=environment,
                )
                if mode == "legacy":
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("cannot determine display width", result.stderr)
                    self.assertIn("undefined variation U+2193 U+FE0F", result.stderr)
                    self.assertNotIn("road symbols must be standalone", result.stderr)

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
                    testcase.assertIn('variables: {[raw] "count"=[raw] "1"}', frames[-1])
                    testcase.assertIn(
                        ">>[chirp(count)]<<",
                        _legacy_view(frames[-1]),
                    )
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

    def test_spidercam_step_unknown_command_notice_flush_failure_stops_loop(self):
        class FailingUnknownNotice(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flushes = 0

            def flush(self):
                self.flushes += 1
                if self.flushes == 3:
                    raise OSError("unknown command notice flush failed")
                return super().flush()

        class CountingInput(io.StringIO):
            def __init__(self):
                super().__init__("invalid\n\n")
                self.read_calls = 0

            def readline(self, *args, **kwargs):
                self.read_calls += 1
                return super().readline(*args, **kwargs)

        output = io.StringIO()
        observation = FailingUnknownNotice()
        step_input = CountingInput()
        with self.assertRaisesRegex(RuntimeError_, "control I/O failed") as caught:
            execute(
                compile_source("[☕ = 0]\n[start]→[chirp(1)]→[end]"),
                output, observation=observation, step_input=step_input,
            )
        self.assertEqual(str(caught.exception.__cause__), "unknown command notice flush failed")
        self.assertEqual(step_input.read_calls, 1)
        self.assertEqual(output.getvalue(), "")

    def test_spidercam_step_control_errors(self):
        class BrokenInput(io.StringIO):
            def __init__(self):
                super().__init__()
                self.read_calls = 0

            def readline(self, size=-1):
                self.read_calls += 1
                raise OSError("controls unavailable")

        broken = BrokenInput()
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "control I/O failed") as caught:
            execute(
                compile_source("[☕ = 0]\n[start]→[chirp(1)]→[end]"), output,
                observation=io.StringIO(), step_input=broken,
            )
        self.assertEqual(str(caught.exception.__cause__), "controls unavailable")
        self.assertEqual(broken.read_calls, 1)
        self.assertEqual(output.getvalue(), "")
        with self.assertRaisesRegex(ValueError, "requires an observation stream"):
            execute(
                compile_source(HELLO.read_text(encoding="utf-8")), io.StringIO(),
                step_input=io.StringIO(),
            )

    def test_spidercam_step_unicode_decode_error_stops_at_read(self):
        class InvalidUtf8Input(io.StringIO):
            def __init__(self):
                super().__init__()
                self.read_calls = 0

            def readline(self, size=-1):
                self.read_calls += 1
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

        controls = InvalidUtf8Input()
        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "control I/O failed") as caught:
            execute(
                compile_source('[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]'),
                output,
                observation=io.StringIO(),
                step_input=controls,
            )
        self.assertIn("invalid start byte", str(caught.exception.__cause__))
        self.assertEqual(controls.read_calls, 1)
        self.assertEqual(output.getvalue(), "")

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
            self.assertIn(
                f'variables: {{[raw] "count"=[raw] "{count}"}}',
                frame,
            )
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
                    self.assertIn(">>" + box + "<<", _legacy_view(frame))
                    self.assertEqual(frame.count(">>"), 1)
                self.assertEqual(output.getvalue(), expected)

    def test_stdout_and_stderr_write_failures_stop_before_next_box(self):
        class BrokenOutput(io.StringIO):
            def write(self, text):
                raise OSError("stdout unavailable")

        class BrokenError(io.StringIO):
            def write(self, text):
                raise OSError("stderr unavailable")

        program = compile_source(
            '[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]'
        )
        stderr = BrokenError()
        with patch("sys.stderr", stderr):
            with self.assertRaisesRegex(RuntimeError_, "output failed") as caught:
                execute(program, BrokenOutput())
        self.assertIn("stdout unavailable", str(caught.exception))
        self.assertNotIn("after", getattr(caught.exception, "args", ()))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dual-broken.dso"
            path.write_text(
                '[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]',
                encoding="utf-8",
            )
            stdout = BrokenOutput()
            stderr = BrokenError()
            with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
                status = main(["run", str(path)])
            self.assertEqual(status, 1)
            self.assertEqual(stderr.getvalue(), "")

    def test_stdout_flush_and_stderr_write_failures_stop_before_next_box(self):
        class FlushBrokenOutput(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flushes = 0

            def flush(self):
                self.flushes += 1
                raise OSError("stdout flush failed")

        class BrokenError(io.StringIO):
            def write(self, text):
                raise OSError("stderr unavailable")

        program = compile_source(
            '[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]'
        )
        # Use the direct executor for the actual flush-before-next-box boundary.
        stdout = FlushBrokenOutput()
        stderr = BrokenError()
        with patch("sys.stderr", stderr):
            with self.assertRaisesRegex(RuntimeError_, "stdout flush failed"):
                execute(program, stdout)
        self.assertEqual(stdout.flushes, 1)
        self.assertEqual(stdout.getvalue(), "before\n")
        self.assertNotIn("after", stdout.getvalue())

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/dev/full").exists(), "requires /dev/full")
    def test_loop_stdout_device_failure_stops_before_loop_completion(self):
        with open("/dev/full", "wb") as broken_stdout:
            result = subprocess.run(
                [sys.executable, str(CLI), "run", str(LOOP)],
                stdout=broken_stdout,
                stderr=subprocess.PIPE,
                check=False,
                timeout=5,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"output failed; some output may already have been written", result.stderr)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/dev/full").exists(), "requires /dev/full")
    def test_stdout_and_stderr_device_failures_return_nonzero_without_next_output(self):
        source = '[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "both-broken.dso"
            path.write_text(source, encoding="utf-8")
            with open("/dev/full", "wb") as broken_stdout, open("/dev/full", "wb") as broken_stderr:
                result = subprocess.run(
                    [sys.executable, str(CLI), "run", str(path)],
                    stdout=broken_stdout,
                    stderr=broken_stderr,
                    check=False,
                    timeout=5,
                )
        self.assertEqual(result.returncode, 1)

    def test_spidercam_output_failure_is_not_ignored(self):
        class BrokenOutput(io.StringIO):
            def write(self, text):
                raise OSError("observation unavailable")

        output = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "SpiderCam output failed"):
            execute(compile_source(HELLO.read_text(encoding="utf-8")), output, observation=BrokenOutput())
        self.assertEqual(output.getvalue(), "")

    def test_spidercam_partial_write_and_flush_failures_stop_execution(self):
        class FailingObservation(io.StringIO):
            def __init__(self, fail_on):
                super().__init__()
                self.fail_on = fail_on
                self.failed = False
                self.flushes = 0

            def write(self, text):
                if self.fail_on == "write" and self.flushes == 2 and not self.failed:
                    self.failed = True
                    super().write(text[:5])
                    raise OSError("write failed")
                return super().write(text)

            def flush(self):
                if self.fail_on == "flush" and self.flushes == 2 and not self.failed:
                    self.failed = True
                    raise OSError("flush failed")
                self.flushes += 1
                return super().flush()

        program = compile_source(
            '[☕ = 0]\n[start]→[chirp("before")]→[chirp("after")]→[end]'
        )
        for failure in ("write", "flush"):
            with self.subTest(failure=failure):
                output = io.StringIO()
                observation = FailingObservation(failure)
                with self.assertRaisesRegex(RuntimeError_, "SpiderCam output failed") as caught:
                    execute(program, output, observation=observation)
                self.assertEqual(str(caught.exception.__cause__), f"{failure} failed")
                self.assertEqual(output.getvalue(), "before\n")
                self.assertIn(">>[chirp(\"before\")]<<", _legacy_view(observation.getvalue()))
                self.assertNotIn(">>[end]<<", observation.getvalue())
                self.assertEqual(observation.flushes, 2)

    def test_spidercam_step_prompt_flush_failure_does_not_read_or_execute(self):
        class FailingPrompt(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flushes = 0

            def flush(self):
                self.flushes += 1
                if self.flushes == 2:
                    raise OSError("prompt flush failed")
                return super().flush()

        class CountingInput(io.StringIO):
            def __init__(self):
                super().__init__("\n")
                self.read_calls = 0

            def readline(self, *args, **kwargs):
                self.read_calls += 1
                return super().readline(*args, **kwargs)

        program = compile_source("[☕ = 0]\n[start]→[chirp(1)]→[end]")
        output = io.StringIO()
        observation = FailingPrompt()
        step_input = CountingInput()
        with self.assertRaisesRegex(RuntimeError_, "control I/O failed") as caught:
            execute(program, output, observation=observation, step_input=step_input)
        self.assertEqual(str(caught.exception.__cause__), "prompt flush failed")
        self.assertEqual(step_input.read_calls, 0)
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

    def test_partial_stdout_write_then_flush_failure_preserves_partial_output(self):
        class PartialThenFlushFailure(io.StringIO):
            def __init__(self):
                super().__init__()
                self.write_calls = 0
                self.flushes = 0

            def write(self, text):
                self.write_calls += 1
                if text == "hello":
                    super().write("he")
                    return 2
                return super().write(text)

            def flush(self):
                self.flushes += 1
                if self.flushes == 2:
                    raise OSError("second flush failed")
                return super().flush()

        program = compile_source(
            '[☕ = 0]\n[start]→[chirp("before")]→[chirp("hello")]→[chirp("later")]→[end]'
        )
        output = PartialThenFlushFailure()
        with self.assertRaisesRegex(RuntimeError_, "second flush failed"):
            execute(program, output)
        self.assertEqual(output.getvalue(), "before\nhe\n")

    def test_final_loop_output_write_failure_keeps_count_at_two_without_exit(self):
        class FailOnThirdLoopOutput(io.StringIO):
            def write(self, text):
                if text == "2":
                    raise OSError("final loop output write failed")
                return super().write(text)

        program = compile_source((FIXTURES / "loop.dso").read_text(encoding="utf-8"))
        output = FailOnThirdLoopOutput()
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "final loop output write failed"):
            execute(program, output, observation=observation)
        self.assertEqual(output.getvalue(), "0\n1\n")
        transcript = observation.getvalue()
        headers = [line for line in transcript.splitlines() if line.startswith("[SpiderCam step=")]
        self.assertEqual(len(headers), 10)
        self.assertEqual(
            headers[-1], "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        )
        final_frame = transcript.rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('variables: {[raw] "count"=[raw] "2"}', final_frame)
        self.assertIn('>>[chirp(count)]<<', final_frame)
        self.assertNotIn('[raw] "count"=[raw] "3"', transcript)
        self.assertNotIn("finished", transcript)

    def test_repeated_stdout_flush_failure_stops_loop_before_update_and_exit(self):
        class RepeatingOutput(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flush_count = 0

            def flush(self):
                self.flush_count += 1
                if self.flush_count == 3:
                    raise OSError("third repeated output flush failed")
                return super().flush()

        program = compile_source((FIXTURES / "loop.dso").read_text(encoding="utf-8"))
        output = RepeatingOutput()
        observation = io.StringIO()
        with self.assertRaisesRegex(RuntimeError_, "third repeated output flush failed"):
            execute(program, output, observation=observation)
        self.assertEqual(output.getvalue(), "0\n1\n2\n")
        self.assertEqual(output.flush_count, 3)
        transcript = observation.getvalue()
        headers = [line for line in transcript.splitlines() if line.startswith("[SpiderCam step=")]
        self.assertEqual(len(headers), 10)
        self.assertEqual(
            headers[-1], "[SpiderCam step=10 before line=5 offset=52 caffeine=7]"
        )
        final_frame = transcript.rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('variables: {[raw] "count"=[raw] "2"}', final_frame)
        self.assertIn('>>[chirp(count)]<<', final_frame)
        self.assertNotIn('[raw] "count"=[raw] "3"', transcript)
        self.assertNotIn("finished", transcript)

    def test_spidercam_loop_observation_flush_failure_stops_before_update(self):
        class FailOnFifthFlush(io.StringIO):
            def __init__(self):
                super().__init__()
                self.flush_count = 0

            def flush(self):
                self.flush_count += 1
                if self.flush_count == 5:
                    raise OSError("loop SpiderCam output failed")
                return super().flush()

        program = compile_source((FIXTURES / "loop.dso").read_text(encoding="utf-8"))
        output = io.StringIO()
        observation = FailOnFifthFlush()
        with self.assertRaisesRegex(RuntimeError_, "SpiderCam output failed"):
            execute(program, output, observation=observation)
        self.assertEqual(output.getvalue(), "0\n")
        self.assertEqual(observation.flush_count, 5)
        transcript = observation.getvalue()
        headers = [line for line in transcript.splitlines() if line.startswith("[SpiderCam step=")]
        self.assertEqual(len(headers), 5)
        self.assertEqual(
            headers[-1], "[SpiderCam step=5 before line=5 offset=67 caffeine=9]"
        )
        final_frame = transcript.rsplit("[SpiderCam step=", 1)[1]
        self.assertIn('variables: {[raw] "count"=[raw] "0"}', final_frame)
        self.assertIn('>>[count = count + 1]<<', final_frame)
        self.assertNotIn('[raw] "count"=[raw] "1"', transcript)
        self.assertNotIn("finished", transcript)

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
                    self.assertIn(
                        '>>[chirp("\\u{1F577}")]<<',
                        _legacy_view(observation.getvalue()),
                    )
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
