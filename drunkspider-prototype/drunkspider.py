"""First, deliberately limited DrunkSpider execution slice."""

import argparse
import io
import importlib
import os
import re
import sys
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from decimal import Context, Decimal, ROUND_HALF_EVEN
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import Protocol, TextIO


IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"
INTEGER = r"[0-9]+"
VALUE = rf"(?:{INTEGER}|{IDENTIFIER})"
CONFIG = re.compile(r"\[☕ *= *([0-9]+) *\]")
BOX = re.compile(r'\[((?:"(?:[^"\\]|\\.)*"|[^\[\]"])*)\]')


def _box_is_incomplete_at_line_end(line: str, start: int) -> bool:
    depth = 0
    quoted = False
    escaped = False
    for character in line[start:]:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character == "[":
            depth += 1
        elif character == "]":
            depth -= 1
            if depth == 0:
                return False
    return depth > 0
EXPRESSION = rf"{VALUE}(?: *\+ *{VALUE})?"
ASSIGN = re.compile(rf"(?:(?:🕸|web) +)?({IDENTIFIER}) *= *({EXPRESSION})")
COMPARISON = re.compile(rf"({VALUE}) *(<=|>=|==|!=|<|>) *({VALUE})")
CONDITIONAL = re.compile(r"(while|if) *\( *(.*?) *\)")
CHIRP = re.compile(rf"chirp\( *({VALUE}) *\)")
CHIRP_STRING = re.compile(r'chirp\( *("(?:[^"\\]|\\.)*") *\)')
FUNCTION_DECLARATION = re.compile(rf" *function +({IDENTIFIER})\( *(.*?) *\)( +returns)? *")
STRING_LITERAL = r'"(?:[^"\\]|\\.)*"'
FUNCTION_VALUE = rf"(?:web +{IDENTIFIER}|{VALUE})"
SCALAR_VALUE = rf"(?:{FUNCTION_VALUE}|{STRING_LITERAL})"
SCALAR_EXPRESSION = rf"{SCALAR_VALUE}(?: *\+ *{SCALAR_VALUE})*"
PARENTHESIZED_SCALAR_EXPRESSION = rf"\(* *{SCALAR_EXPRESSION} *\)*"
FUNCTION_PARAMETER = re.compile(rf"({IDENTIFIER})(?: *= *(.+))?")
SHARED_REFERENCE = re.compile(rf"\bweb +({IDENTIFIER})\b")
STRING_TOKEN = re.compile(STRING_LITERAL)
LOGICAL_NOT = re.compile(rf"! *({SCALAR_VALUE})")
LOGICAL_OPERATOR = re.compile(r" *(&&|\|\|) *")
LOGICAL_OPEN = re.compile(r"\( *")
LOGICAL_CLOSE = re.compile(r" *\)")
FUNCTION_CHIRP = re.compile(r"chirp\( *(.*\S) *\)")
CALL = (
    rf"({IDENTIFIER})\( *((?:{PARENTHESIZED_SCALAR_EXPRESSION}"
    rf"(?: *, *{PARENTHESIZED_SCALAR_EXPRESSION})*)?) *\)"
)
FUNCTION_CALL_PATTERN = rf"({IDENTIFIER})\( *(.*) *\)"
FUNCTION_CALL = re.compile(FUNCTION_CALL_PATTERN)
CALL_ASSIGN = re.compile(rf"(?:(?:🕸|web|local) +)?({IDENTIFIER}) *= *{CALL}")
RETURN = re.compile(r"return(?: +(.+))?")
EAT = re.compile(rf"eat +(🪰|fly) +as +(web +)?({IDENTIFIER})")
VALUE_BUILTIN_ARITY = {
    "toNumber": 1, "canConvertToNumber": 1, "toString": 1, "trim": 1, "length": 1,
    "containsText": 2, "startsWith": 2, "endsWith": 2,
    "findText": 2, "findTextLast": 2,
    "substring": 3, "replace": 3,
}
VALUE_BUILTINS = frozenset(VALUE_BUILTIN_ARITY)
PREDICATE_BUILTINS = frozenset({"canConvertToNumber", "containsText", "startsWith", "endsWith"})
BUILTIN_ARGUMENT = PARENTHESIZED_SCALAR_EXPRESSION
BUILTIN_ARGUMENTS = rf"(?:{BUILTIN_ARGUMENT}(?: *, *{BUILTIN_ARGUMENT})*)?"
VALUE_CALL_PATTERN = rf"({'|'.join(sorted(VALUE_BUILTINS))})\( *({BUILTIN_ARGUMENTS}) *\)"
VALUE_CALL = re.compile(VALUE_CALL_PATTERN)
VALUE_CALL_ASSIGN = re.compile(rf"(?:(?:🕸|web|local) +)?({IDENTIFIER}) *= *{VALUE_CALL_PATTERN}")
FUNCTION_ASSIGN = re.compile(rf"(?:(?:🕸|web|local) +)?({IDENTIFIER}) *= *(.*)")
INTEGER_TEXT = re.compile(r"[+-]?(?:0|[1-9][0-9]*)")
# Unicode 18.0.0 White_Space, excluding the extra U+001C..U+001F removed by str.strip().
TRIM_WHITE_SPACE = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u0085\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
BRANCH_LABELS = {"if": ("true", "false"), "while": ("true", "false"), "eat": ("input", "done")}
RuntimeValue = int | str | bool
FUNCTION_RESERVED_NAMES = frozenset({
    "start", "end", "chirp", "while", "if", "web", "function", "return", "weave", "publish",
    "true", "false", "local", "eat", "input", "done", "coffee", "cf", "home", "fly",
}) | VALUE_BUILTINS
ALIAS_RESERVED_NAMES = frozenset({"coffee", "cf", "web", "home", "fly"})
RESERVED_VARIABLE_NAMES = ALIAS_RESERVED_NAMES
MAX_CALL_DEPTH = 256
ARROWS = {"→": (0, 1), "←": (0, -1), "↓": (1, 0), "↑": (-1, 0)}
WIRE_PORTS = {
    "─": ((0, -1), (0, 1)),
    "│": ((-1, 0), (1, 0)),
    "┌": ((0, 1), (1, 0)),
    "┐": ((0, -1), (1, 0)),
    "└": ((0, 1), (-1, 0)),
    "┘": ((0, -1), (-1, 0)),
}
UNICODE_DATA_ENV = "DRUNKSPIDER_UNICODE_DATA"


class DisplayWidthData(Protocol):
    def display_segments(self, text: str) -> tuple[tuple[int, int, int], ...]: ...

    def display_width(self, text: str) -> int: ...


class SpiderError(Exception):
    pass


DIAGNOSTIC_SOURCE_LINE_MAX_BYTES = 512
DIAGNOSTIC_CODEPOINT_MAX_COUNT = 16
BIDI_CONTROL_CODEPOINTS = frozenset({
    0x061C, 0x200E, 0x200F,
    0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
})


def _format_codepoints(text: str) -> str:
    codepoints = [f"U+{ord(char):04X}" for char in text]
    visible = " ".join(codepoints[:DIAGNOSTIC_CODEPOINT_MAX_COUNT])
    remaining = len(codepoints) - DIAGNOSTIC_CODEPOINT_MAX_COUNT
    if remaining > 0:
        visible += f" ... (+{remaining} more)"
    return visible


def _needs_visible_escape(char: str) -> bool:
    codepoint = ord(char)
    return (
        codepoint <= 0x1F
        or 0x7F <= codepoint <= 0x9F
        or codepoint in BIDI_CONTROL_CODEPOINTS
        or codepoint in {0x200B, 0x2028, 0x2029, 0xFEFF}
    )


def _escape_external_content(value: str) -> tuple[str, bool]:
    escaped = False
    content = []
    for char in value:
        if _needs_visible_escape(char):
            content.append(f"\\u{{{ord(char):04X}}}")
            escaped = True
        elif char == "\\":
            content.append("\\\\")
        elif char == '"':
            content.append('\\"')
        elif 0xDC80 <= ord(char) <= 0xDCFF:
            content.append(f"\\x{ord(char) - 0xDC00:02X}")
            escaped = True
        else:
            content.append(char)
    return "".join(content), escaped


@lru_cache(maxsize=256)
def safe_display(value: str) -> str:
    content, escaped = _escape_external_content(value)
    label = "escaped" if escaped else "raw"
    return f'[{label}] "{content}"'


def bounded_safe_marked_line(line: str, offset: int) -> str | None:
    chars = list(line)
    index = max(0, offset)
    at_end = index >= len(chars)
    char_index = len(chars) if at_end else index
    tokens = [_escape_external_content(char)[0] for char in chars]
    target = "" if at_end else tokens[index]
    core = ">>" + target + "<<"
    left = tokens[:char_index]
    right = tokens[char_index + (0 if at_end else 1):]
    left_sizes = [0]
    for token in left:
        left_sizes.append(left_sizes[-1] + len(token.encode("utf-8")))
    right_sizes = [0]
    for token in right:
        right_sizes.append(right_sizes[-1] + len(token.encode("utf-8")))
    left_candidates = [
        (omitted, left_sizes[-1] - left_sizes[omitted])
        for omitted in range(len(left), -1, -1)
        if left_sizes[-1] - left_sizes[omitted] <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES
    ]
    right_candidates = [
        (len(right) - selected, right_sizes[selected])
        for selected in range(len(right) + 1)
        if right_sizes[selected] <= DIAGNOSTIC_SOURCE_LINE_MAX_BYTES
    ]
    escape_prefix = [0]
    for char in chars:
        escape_prefix.append(escape_prefix[-1] + int(_needs_visible_escape(char)))

    best = None
    best_key = None
    for omitted_left, left_context in left_candidates:
        for omitted_right, right_context in right_candidates:
            left_truncated = omitted_left > 0
            right_truncated = omitted_right > 0
            truncation = (
                " [truncated: left,right]" if left_truncated and right_truncated
                else " [truncated: left]" if left_truncated
                else " [truncated: right]" if right_truncated
                else ""
            )
            right_end = len(chars) - omitted_right
            has_visible_escape = escape_prefix[right_end] > escape_prefix[omitted_left]
            label = "[escaped]" if has_visible_escape else "[raw]"
            size = (
                len(label.encode("ascii")) + 3 + len(core.encode("utf-8"))
                + left_context + right_context + len(truncation.encode("ascii"))
            )
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES:
                continue
            context_total = left_context + right_context
            key = (-context_total, abs(left_context - right_context), -left_context)
            if best_key is None or key < best_key:
                best_key = key
                best = (omitted_left, omitted_right, truncation, label)

    if best is None:
        return None
    omitted_left, omitted_right, truncation, label = best
    if truncation and any(not char.isascii() for char in chars):
        return None
    right_end = len(right) - omitted_right
    content = (
        "".join(left[omitted_left:]) + core + "".join(right[:right_end]) + truncation
    )
    return f'{label} "{content}"'


def bounded_marked_line(line: str, offset: int) -> str:
    chars = list(line)
    index = max(0, offset)
    if index >= len(chars):
        target = ""
        char_index = len(chars)
    else:
        target = chars[index]
        char_index = index

    left = chars[:char_index]
    right = chars[char_index + (1 if index < len(chars) else 0):]
    core = ">>" + target + "<<"

    left_sizes = [0]
    for char in left:
        left_sizes.append(left_sizes[-1] + len(char.encode("utf-8")))
    right_sizes = [0]
    for char in right:
        right_sizes.append(right_sizes[-1] + len(char.encode("utf-8")))

    best = None
    best_key = None
    for omitted_left in range(len(left) + 1):
        left_context = left_sizes[-1] - left_sizes[omitted_left]
        for omitted_right in range(len(right) + 1):
            right_context = right_sizes[len(right) - omitted_right]
            left_truncated = omitted_left > 0
            right_truncated = omitted_right > 0
            label = (
                " [truncated: left,right]" if left_truncated and right_truncated
                else " [truncated: left]" if left_truncated
                else " [truncated: right]" if right_truncated
                else ""
            )
            size = len(core.encode("utf-8")) + left_context + right_context + len(label.encode("utf-8"))
            if size > DIAGNOSTIC_SOURCE_LINE_MAX_BYTES:
                continue
            context_total = left_context + right_context
            key = (-context_total, abs(left_context - right_context), -left_context)
            if best_key is None or key < best_key:
                best_key = key
                best = (omitted_left, omitted_right, label)

    if best is None:
        return core
    omitted_left, omitted_right, label = best
    return "".join(left[omitted_left:]) + core + "".join(right[:len(right) - omitted_right]) + label


@dataclass(frozen=True)
class Diagnostic:
    row: int
    offset: int
    message: str
    hint: str = ""
    severity: str = "error"

    def __str__(self) -> str:
        return f"line {self.row}, column {self.offset}: {self.message}"

    def render(
        self, filename: Path, source_lines: list[str], *, source_context: bool = True,
    ) -> str:
        result = (
            f"{safe_display(str(filename))}:{self.row}:{self.offset}: "
            f"{self.severity}: {safe_display(self.message)}\n"
            f"  location: line {self.row}, column {self.offset} (code-point offset, not display cells)"
        )
        if source_context:
            line = source_lines[self.row - 1]
            index = len(line) if self.offset <= 0 else self.offset - 1
            marked = bounded_safe_marked_line(line, index)
            if marked is None:
                result += "\n  source context omitted: cannot safely bound this line"
            else:
                result += f"\n  {self.row} | {marked}"
        if self.hint:
            result += f"\n  hint: {safe_display(self.hint)}"
        return result


class CompileError(SpiderError):
    def __init__(
        self, message: str | tuple[Diagnostic, ...], *, warnings: tuple[Diagnostic, ...] = (),
    ):
        self.warnings = warnings
        self.diagnostics = () if isinstance(message, str) else message
        super().__init__(
            message if isinstance(message, str)
            else "\n".join(str(diagnostic) for diagnostic in message)
        )


@lru_cache(maxsize=1)
def _load_display_width_data(directory: str) -> DisplayWidthData:
    experiment_dir = Path(__file__).resolve().parent.parent / "scripts" / "unicode-experiment"
    if not experiment_dir.is_dir():
        raise CompileError(
            "experimental display mode requires the scripts/unicode-experiment source directory"
        )
    experiment_path = str(experiment_dir)
    if experiment_path not in sys.path:
        sys.path.insert(0, experiment_path)
    try:
        width_subset = importlib.import_module("width_subset")
    except ImportError as error:
        raise CompileError(
            "experimental display mode requires graphemeu 0.11.0 and its Unicode experiment modules"
        ) from error
    try:
        return width_subset.WidthData.load(Path(directory))
    except (OSError, UnicodeError, ValueError, ImportError) as error:
        raise CompileError(
            f"cannot load experimental Unicode 18.0 data from {directory}: {error}"
        ) from error


def load_display_width_data() -> DisplayWidthData:
    directory = os.environ.get(UNICODE_DATA_ENV)
    if directory == "":
        raise CompileError(
            f"{UNICODE_DATA_ENV} must name a non-empty Unicode data directory when set"
        )
    if directory is None:
        directory = str(
            Path(__file__).resolve().parents[1] / "unicode-data" / "18.0.0"
        )
    return _load_display_width_data(directory)


class RuntimeError_(SpiderError):
    def __init__(self, message: str, *, diagnostic: Diagnostic | None = None):
        self.diagnostic = diagnostic
        super().__init__(str(diagnostic) if diagnostic is not None else message)


class ExecutionInterrupted(SpiderError):
    pass


@dataclass(frozen=True)
class Instruction:
    kind: str
    value: str = ""
    name: str = ""
    arguments: tuple[str, ...] = ()
    shared: bool = False
    local: bool = False
    logic: tuple[tuple[str, int | None], ...] = ()
    function_call: bool = False
    function_negated: bool = False
    function_comparison_operator: str = ""
    function_comparison_operand: str = ""
    function_comparison_on_left: bool = False
    function_comparison_value: RuntimeValue | None = None
    function_comparison_negated: bool = False


@dataclass(frozen=True)
class Edge:
    target: int
    label: str = ""


@dataclass(frozen=True)
class ExecutionMap:
    instructions: tuple[Instruction, ...]
    outgoing: tuple[tuple[Edge, ...], ...]
    positions: tuple[tuple[int, int], ...]
    start: int
    end_columns: tuple[int, ...]
    warnings: tuple[Diagnostic, ...]
    automatic_local_names: frozenset[str] = frozenset()

    @property
    def local_names(self) -> frozenset[str]:
        return self.automatic_local_names | frozenset(
            instruction.name for instruction in self.instructions if instruction.local
        )


@dataclass(frozen=True)
class Function:
    name: str
    parameters: tuple[str, ...]
    returns: bool
    execution_map: ExecutionMap
    defaults: tuple[str, ...] = ()
    default_positions: tuple[tuple[int, int], ...] = ()

    @property
    def required_arguments(self) -> int:
        return len(self.parameters) - sum(bool(expression) for expression in self.defaults)


@dataclass(frozen=True)
class Program:
    caffeine: int
    execution_map: ExecutionMap
    source_lines: tuple[str, ...]
    coordinate_mode: str
    functions: tuple[Function, ...] = ()
    experimental_functions: bool = False

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return self.execution_map.warnings + tuple(
            warning for function in self.functions for warning in function.execution_map.warnings
        )

    @property
    def uses_input(self) -> bool:
        return any(
            instruction.kind == "eat"
            for execution_map in (self.execution_map, *(function.execution_map for function in self.functions))
            for instruction in execution_map.instructions
        )


MAX_INTEGER_SIGNIFICANT_DIGITS = 34
TO_STRING_LIMIT = 10000


def convert_integer(value: RuntimeValue) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if INTEGER_TEXT.fullmatch(value) and len(value.lstrip("+-")) <= MAX_INTEGER_SIGNIFICANT_DIGITS:
        return int(value)
    return None


def format_runtime_value(value: RuntimeValue) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else format(Decimal(value), "f")


def to_string_value(value: RuntimeValue) -> str:
    text = format_runtime_value(value)
    return text if len(text) <= TO_STRING_LIMIT else text[:TO_STRING_LIMIT - 1] + "…"


def parse_value(value: str) -> str:
    if value.isascii() and value.isdigit():
        if len(value.lstrip("0")) > MAX_INTEGER_SIGNIFICANT_DIGITS:
            raise CompileError("integer literal exceeds 34 significant digits")
    return value


def parse_string(literal: str) -> str:
    escapes = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}
    result: list[str] = []
    position = 1
    while position < len(literal) - 1:
        char = literal[position]
        if char != "\\":
            result.append(char)
            position += 1
            continue
        position += 1
        escaped = literal[position]
        if escaped in escapes:
            result.append(escapes[escaped])
            position += 1
        elif escaped == "u":
            match = re.match(r"u\{([0-9a-fA-F]{1,6})\}", literal[position:])
            if match is None:
                raise CompileError("invalid Unicode escape")
            value = int(match.group(1), 16)
            if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                raise CompileError("Unicode escape is not a scalar value")
            result.append(chr(value))
            position += len(match.group(0))
        else:
            raise CompileError(f"unsupported escape: \\{escaped}")
    return "".join(result)


def validate_function_expression(expression: str) -> None:
    for operand in value_expression_leaf_operands(expression):
        if re.fullmatch(STRING_LITERAL, operand):
            parse_string(operand)
        else:
            call = FUNCTION_CALL.fullmatch(unwrap_outer_parentheses(operand))
            if call is not None and call.group(1) not in VALUE_BUILTINS:
                raise CompileError("unsupported or invalid expression")
            parse_value(operand)


def expression_operands(expression: str) -> tuple[str, ...]:
    operands = value_expression_parts(expression)
    if operands is None:
        raise CompileError("unsupported or invalid expression")
    return operands


def compile_logic(expression: str, line_number: int) -> tuple[tuple[str, int | None], ...]:
    """Compile parenthesized operands and forward short-circuit jumps without recursion."""
    # None evaluates an operand, zero checks its type, a positive target also branches.
    steps: list[tuple[str, int | None]] = []
    # Each level keeps pending AND and OR jumps. AND ends at the next OR;
    # OR ends at the closing parenthesis of this level.
    levels: list[tuple[list[int], list[int]]] = [([], [])]
    pos = 0
    need_operand = True
    while True:
        pending_and, pending_or = levels[-1]
        if need_operand:
            if group := logical_group_parts(expression, pos):
                operand, end = group
                if predicate := logical_predicate_parts(operand):
                    name, arguments_text, _ = predicate
                    parse_builtin_arguments(name, arguments_text, line_number)
                else:
                    if not (
                        re.fullmatch(SCALAR_VALUE, operand)
                        or LOGICAL_NOT.fullmatch(operand)
                        or logical_comparison_not_parts(operand)
                        or logical_expression_not_parts(operand)
                        or comparison_parts(operand)
                    ):
                        raise CompileError("unsupported logical operand")
                    validate_expression(operand, line_number)
                steps.append((operand, None))
                pos = end
                need_operand = False
            elif opening := LOGICAL_OPEN.match(expression, pos):
                levels.append(([], []))
                pos = opening.end()
            else:
                raise CompileError("expected a parenthesized logical operand")
            continue

        operator = LOGICAL_OPERATOR.match(expression, pos)
        if operator and operator.group(1) == "&&":
            pending_and.append(len(steps))
            steps.append(("&&", 0))
        else:
            if pending_and:
                steps.append(("&&", 0))
            for index in pending_and:
                steps[index] = ("&&", len(steps))
            if operator:
                pending_and.clear()
                pending_or.append(len(steps))
                steps.append(("||", 0))
            else:
                if not pending_and and not pending_or:
                    raise CompileError("expected && or || between parenthesized conditions")
                if not pending_and:
                    steps.append(("||", 0))
                for index in pending_or:
                    steps[index] = ("||", len(steps))
                levels.pop()
                if not levels and pos == len(expression):
                    return tuple(steps)
                closing = LOGICAL_CLOSE.match(expression, pos)
                if not levels or not closing:
                    raise CompileError("unbalanced or invalid logical expression")
                pos = closing.end()
                continue
        pos = operator.end()
        need_operand = True


def comparison_parts(
    expression: str, *, allow_function_calls: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    expression = unwrap_outer_parentheses(expression)

    def normalized_operand(operand: str) -> str | None:
        unwrapped_operand = unwrap_outer_parentheses(operand)
        unwrapped_parts = value_expression_parts(unwrapped_operand)
        if (
            value_expression_parts(operand) is None
            and (
                value_builtin_call_parts(unwrapped_operand) is not None
                or unwrapped_parts is not None and len(unwrapped_parts) > 1
            )
        ):
            operand = unwrapped_operand
        if (
            value_expression_parts(operand) is None
            and not logical_expression_parts(operand)
            and not logical_expression_not_parts(operand)
            and not (
                allow_function_calls
                and FUNCTION_CALL.fullmatch(unwrap_outer_parentheses(operand))
            )
        ):
            return None
        return operand

    operands: list[str] = []
    operators: list[str] = []
    start = 0
    depth = 0
    quoted = False
    escaped = False
    position = 0
    while position < len(expression):
        character = expression[position]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            position += 1
            continue
        if character == '"':
            quoted = True
            position += 1
            continue
        if character == "(":
            depth += 1
            position += 1
            continue
        if character == ")":
            depth -= 1
            if depth < 0:
                return None
            position += 1
            continue
        operator = next(
            (candidate for candidate in ("<=", ">=", "==", "!=", "<", ">")
             if depth == 0 and expression.startswith(candidate, position)),
            None,
        )
        if operator is None:
            position += 1
            continue
        operand = normalized_operand(expression[start:position].strip(" "))
        if operand is None:
            return None
        operands.append(operand)
        operators.append(operator)
        position += len(operator)
        start = position
    final_operand = normalized_operand(expression[start:].strip(" "))
    if depth or quoted or not operators or final_operand is None:
        return None
    operands.append(final_operand)
    return tuple(operands), tuple(operators)


def parenthesized_parts(expression: str, opening_position: int) -> tuple[str, int] | None:
    if opening_position >= len(expression) or expression[opening_position] != "(":
        return None
    depth = 1
    quoted = False
    escaped = False
    for position in range(opening_position + 1, len(expression)):
        character = expression[position]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return expression[opening_position + 1:position], position + 1
    return None


def unwrap_outer_parentheses(expression: str) -> str:
    expression = expression.strip(" ")
    while (
        (group := parenthesized_parts(expression, 0)) is not None
        and group[1] == len(expression)
    ):
        expression = group[0].strip(" ")
    return expression


def value_builtin_call_parts(expression: str) -> tuple[str, str] | None:
    opening = re.match(rf"({IDENTIFIER})\(", expression)
    if opening is None or opening.group(1) not in VALUE_BUILTINS:
        return None
    call = parenthesized_parts(expression, opening.end() - 1)
    if call is None or expression[call[1]:].strip(" "):
        return None
    return opening.group(1), call[0]


def value_expression_parts(expression: str) -> tuple[str, ...] | None:
    unwrapped = unwrap_outer_parentheses(expression)
    if unwrapped != expression and _has_top_level_addition(unwrapped):
        expression = unwrapped

    operands: list[str] = []
    start = 0
    depth = 0
    quoted = False
    escaped = False
    position = 0
    while position < len(expression):
        character = expression[position]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            position += 1
            continue
        if character == '"':
            quoted = True
            position += 1
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                return None
        elif character == "+" and depth == 0:
            operand = expression[start:position].strip(" ")
            if not _is_value_expression_operand(operand):
                return None
            operands.append(operand)
            start = position + 1
        position += 1
    final_operand = expression[start:].strip(" ")
    if depth or quoted or not _is_value_expression_operand(final_operand):
        return None
    operands.append(final_operand)
    return tuple(operands)


def _is_value_expression_operand(operand: str) -> bool:
    if re.fullmatch(SCALAR_VALUE, operand) or value_builtin_call_parts(operand) is not None:
        return True
    unwrapped = unwrap_outer_parentheses(operand)
    return (
        unwrapped != operand
        and (
            value_builtin_call_parts(unwrapped) is not None
            or _has_top_level_addition(unwrapped)
        )
    )


def _has_top_level_addition(expression: str) -> bool:
    depth = 0
    quoted = False
    escaped = False
    for character in expression:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == "+" and depth == 0:
            return True
    return False


def value_expression_leaf_operands(expression: str) -> tuple[str, ...]:
    leaves: list[str] = []
    pending = [expression]
    while pending:
        operands = expression_operands(pending.pop())
        for operand in reversed(operands):
            unwrapped = unwrap_outer_parentheses(operand)
            if unwrapped != operand and _has_top_level_addition(unwrapped):
                pending.append(unwrapped)
            else:
                leaves.append(operand)
    return tuple(leaves)


def logical_group_parts(expression: str, opening_position: int) -> tuple[str, int] | None:
    group = parenthesized_parts(expression, opening_position)
    if group is None:
        return None
    inner, end = group
    inner = inner.strip(" ")
    if not inner or inner.startswith("(") or has_top_level_logical_operator(inner):
        return None
    return inner, end


def has_top_level_logical_operator(expression: str) -> bool:
    depth = 0
    quoted = False
    escaped = False
    position = 0
    while position < len(expression):
        character = expression[position]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            position += 1
            continue
        if character == '"':
            quoted = True
            position += 1
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif depth == 0 and (expression.startswith("&&", position) or expression.startswith("||", position)):
            return True
        position += 1
    return False


def logical_expression_parts(expression: str) -> str | None:
    expression = expression.strip(" ")
    group = parenthesized_parts(expression, 0)
    while group is not None and group[1] == len(expression):
        expression = group[0].strip(" ")
        group = parenthesized_parts(expression, 0)
    return expression if has_top_level_logical_operator(expression) else None


def logical_comparison_not_parts(expression: str) -> str | None:
    negation = re.match(r"! *\(", expression)
    if negation is None:
        return None
    group = parenthesized_parts(expression, negation.end() - 1)
    if group is None or expression[group[1]:].strip(" "):
        return None
    comparison = group[0].strip(" ")
    return comparison if comparison_parts(comparison) is not None else None


def logical_expression_not_parts(expression: str) -> str | None:
    negation = re.match(r"! *\(", expression)
    if negation is None:
        return None
    group = parenthesized_parts(expression, negation.end() - 1)
    if group is None or expression[group[1]:].strip(" "):
        return None
    return logical_expression_parts(group[0])


def validate_expression(expression: str, line_number: int = 0) -> None:
    if negation := LOGICAL_NOT.fullmatch(expression):
        operands = (negation.group(1),)
    elif negated_comparison := logical_comparison_not_parts(expression):
        comparison = comparison_parts(negated_comparison)
        assert comparison is not None
        operands = comparison[0]
    elif negated_logic := logical_expression_not_parts(expression):
        compile_logic(negated_logic, line_number)
        return
    elif predicate := logical_predicate_parts(expression):
        parse_builtin_arguments(predicate[0], predicate[1], line_number)
        return
    elif logical_expression := logical_expression_parts(expression):
        compile_logic(logical_expression, line_number)
        return
    elif comparison := comparison_parts(expression):
        operands = comparison[0]
    else:
        if builtin := value_builtin_call_parts(expression):
            name, arguments_text = builtin
            parse_builtin_arguments(name, arguments_text, line_number)
            return
        operands = expression_operands(expression)
    for value in operands:
        if logical_expression := logical_expression_parts(value):
            compile_logic(logical_expression, line_number)
            continue
        if logical_expression := logical_expression_not_parts(value):
            compile_logic(logical_expression, line_number)
            continue
        for operand in value_expression_leaf_operands(value):
            builtin_operand = unwrap_outer_parentheses(operand)
            if builtin := (
                value_builtin_call_parts(operand)
                or value_builtin_call_parts(builtin_operand)
            ):
                name, arguments_text = builtin
                parse_builtin_arguments(name, arguments_text, line_number)
            elif operand.startswith('"'):
                parse_string(operand)
            else:
                parse_value(operand)


def function_comparison_parts(
    expression: str, line_number: int,
) -> tuple[str, tuple[str, ...], str, str, bool, bool] | None:
    negated = False
    negation = re.match(r"! *\(", expression)
    if negation is not None:
        group = parenthesized_parts(expression, negation.end() - 1)
        if group is not None and not expression[group[1]:].strip(" "):
            expression = group[0].strip(" ")
            negated = True
    expression = unwrap_outer_parentheses(expression)
    comparison = comparison_parts(expression, allow_function_calls=True)
    if comparison is None:
        return None
    operands, operators = comparison
    function_calls = [
        (index, call)
        for index, operand in enumerate(operands)
        if (call := FUNCTION_CALL.fullmatch(unwrap_outer_parentheses(operand))) is not None
        and call.group(1) not in FUNCTION_RESERVED_NAMES
    ]
    if not function_calls:
        return None
    if len(function_calls) != 1 or len(operators) != 1:
        raise CompileError(
            f"line {line_number}: comparisons support one function call in a single comparison"
        )
    function_index, function_call = function_calls[0]
    name, arguments_text = function_call.groups()
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(arguments_text)
    )
    for argument in arguments:
        validate_function_expression(argument)
    other_operand = operands[1 - function_index]
    validate_expression(other_operand, line_number)
    return name, arguments, operators[0], other_operand, function_index == 0, negated


def builtin_arity_message(name: str) -> str:
    count = VALUE_BUILTIN_ARITY[name]
    expected = "one supported argument" if count == 1 else f"{count} supported arguments"
    return f"{name} expects exactly {expected}"


def split_builtin_arguments(text: str) -> tuple[str, ...]:
    text = text.strip(" ")
    if not text:
        return ()
    arguments: list[str] = []
    start = 0
    depth = 0
    quoted = False
    escaped = False
    for position, character in enumerate(text):
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == "," and depth == 0:
            arguments.append(text[start:position].strip(" "))
            start = position + 1
    arguments.append(text[start:].strip(" "))
    return tuple(arguments)


def logical_predicate_parts(expression: str) -> tuple[str, str, bool] | None:
    negated = re.match(r"! *", expression)
    if negated is not None:
        expression = expression[negated.end():]
    call = value_builtin_call_parts(expression)
    if call is None or call[0] not in PREDICATE_BUILTINS:
        return None
    return call[0], call[1], negated is not None


def conditional_parts(content: str) -> tuple[str, str] | None:
    opening = re.match(r"(while|if) *\(", content)
    if opening is None:
        return None
    condition = parenthesized_parts(content, opening.end() - 1)
    if condition is None or content[condition[1]:].strip(" "):
        return None
    return opening.group(1), condition[0].strip(" ")


def parse_builtin_arguments(name: str, text: str, line_number: int) -> tuple[str, ...]:
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(text)
    )
    if len(arguments) != VALUE_BUILTIN_ARITY[name]:
        raise CompileError(f"line {line_number}: {builtin_arity_message(name)}")
    for argument in arguments:
        if nested_call := value_builtin_call_parts(argument):
            parse_builtin_arguments(nested_call[0], nested_call[1], line_number)
        elif comparison_parts(argument) is not None:
            validate_expression(argument, line_number)
        elif (
            logical_comparison_not_parts(argument)
            or logical_expression_not_parts(argument)
            or LOGICAL_NOT.fullmatch(argument)
            or logical_predicate_parts(argument)
        ):
            validate_expression(argument, line_number)
        elif logical_expression := logical_expression_parts(argument):
            compile_logic(logical_expression, line_number)
        elif value_expression_parts(argument) is not None:
            validate_expression(argument, line_number)
        else:
            raise CompileError(f"line {line_number}: unsupported or invalid builtin argument")
    return arguments


def function_call_expression_parts(
    expression: str, line_number: int,
) -> tuple[str, tuple[str, ...], bool] | None:
    expression = unwrap_outer_parentheses(expression)
    negation = re.fullmatch(r"! *(.*)", expression)
    negated = negation is not None
    call_expression = negation.group(1) if negation is not None else expression
    if negation is not None:
        call_expression = unwrap_outer_parentheses(call_expression)
    call = FUNCTION_CALL.fullmatch(call_expression)
    if call is None:
        return None
    name, arguments_text = call.groups()
    if name in FUNCTION_RESERVED_NAMES:
        return None
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(arguments_text)
    )
    for argument in arguments:
        validate_function_expression(argument)
    return name, arguments, negated


def parse_instruction(
    content: str, line_number: int, *, experimental_functions: bool = False,
    function_map: bool = False,
) -> Instruction:
    labels = ("true", "false", "input", "done") if experimental_functions else ("true", "false")
    if content in labels:
        return Instruction("label", content)
    if content.strip(" ") in labels:
        raise CompileError(f"line {line_number}: exit labels cannot contain padding spaces")
    content = content.strip(" ")
    if content in ("start", "end"):
        return Instruction(content)
    if experimental_functions:
        assigned_builtin = VALUE_CALL_ASSIGN.fullmatch(content)
        builtin_call_match = VALUE_CALL.fullmatch(content)
        builtin_call = None
        if builtin_call_match is None:
            candidate_call = value_builtin_call_parts(content)
            if candidate_call is not None and any(
                (parts := value_expression_parts(argument)) is not None and len(parts) > 1
                for argument in split_builtin_arguments(candidate_call[1])
            ):
                builtin_call = candidate_call
        if assigned_builtin is not None or builtin_call is not None:
            if assigned_builtin is not None:
                destination, name, expression = assigned_builtin.groups()
            else:
                assert builtin_call is not None
                name, expression = builtin_call
                destination = ""
            arguments = parse_builtin_arguments(name, expression, line_number)
            return Instruction(
                "value_builtin", name, destination, arguments,
                content.startswith(("web ", "🕸 ")), content.startswith("local "),
            )
        if builtin_call_match is not None:
            name, expression = builtin_call_match.groups()
            arguments = parse_builtin_arguments(name, expression, line_number)
            return Instruction(
                "value_builtin", name, "", arguments,
                content.startswith(("web ", "🕸 ")), content.startswith("local "),
            )
        if eaten := EAT.fullmatch(content):
            _, shared, destination = eaten.groups()
            if destination in FUNCTION_RESERVED_NAMES:
                raise CompileError(f"line {line_number}: input destination is reserved: {destination}")
            return Instruction("eat", name=destination, shared=bool(shared))
        if content == "function start" and function_map:
            return Instruction("function_start")
        if returned := RETURN.fullmatch(content):
            if not function_map:
                raise CompileError(f"line {line_number}: return is only available inside a function")
            expression = returned.group(1) or ""
            if expression:
                while (
                    (group := parenthesized_parts(expression, 0)) is not None
                    and group[1] == len(expression)
                ):
                    expression = group[0].strip(" ")
                if function_comparison := function_comparison_parts(expression, line_number):
                    name, arguments, operator, operand, on_left, negated = function_comparison
                    return Instruction(
                        "return_comparison", name, arguments=arguments,
                        function_comparison_operator=operator,
                        function_comparison_operand=operand,
                        function_comparison_on_left=on_left,
                        function_comparison_negated=negated,
                    )
                negation = re.match(r"! *", expression)
                candidate = expression[negation.end():] if negation is not None else expression
                candidate = candidate.strip(" ")
                unwrapped = False
                while group := parenthesized_parts(candidate, 0):
                    if candidate[group[1]:].strip(" "):
                        break
                    candidate = group[0].strip(" ")
                    unwrapped = True
                if unwrapped:
                    comparison_expression = f"!({candidate})" if negation is not None else candidate
                    if function_comparison := function_comparison_parts(
                        comparison_expression, line_number,
                    ):
                        name, arguments, operator, operand, on_left, negated = function_comparison
                        return Instruction(
                            "return_comparison", name, arguments=arguments,
                            function_comparison_operator=operator,
                            function_comparison_operand=operand,
                            function_comparison_on_left=on_left,
                            function_comparison_negated=negated,
                        )
                    if comparison_parts(candidate, allow_function_calls=True) is not None:
                        expression = comparison_expression
                function_call = function_call_expression_parts(expression, line_number)
                if function_call is None:
                    negation = re.match(r"! *", expression)
                    candidate = expression[negation.end():] if negation is not None else expression
                    candidate = candidate.strip(" ")
                    unwrapped = False
                    while group := parenthesized_parts(candidate, 0):
                        if candidate[group[1]:].strip(" "):
                            break
                        candidate = group[0].strip(" ")
                        unwrapped = True
                    if unwrapped:
                        prefix = "!" if negation is not None else ""
                        function_call = function_call_expression_parts(
                            f"{prefix}{candidate}", line_number,
                        )
                if function_call is not None:
                    name, arguments, negated = function_call
                    return Instruction(
                        "return_call", name, arguments=arguments, function_negated=negated,
                    )
                if (
                    comparison_parts(expression)
                    or logical_comparison_not_parts(expression)
                    or logical_predicate_parts(expression)
                    or logical_expression_parts(expression)
                    or logical_expression_not_parts(expression)
                    or LOGICAL_NOT.fullmatch(expression)
                ):
                    validate_expression(expression, line_number)
                else:
                    validate_function_expression(expression)
            return Instruction("return", expression)
        assigned_call = CALL_ASSIGN.fullmatch(content)
        call = FUNCTION_CALL.fullmatch(content)
        if assigned_call is not None or call is not None:
            if assigned_call is not None:
                destination, name, arguments_text = assigned_call.groups()
            else:
                assert call is not None
                name, arguments_text = call.groups()
                destination = ""
            if name in VALUE_BUILTINS:
                raise CompileError(f"line {line_number}: {builtin_arity_message(name)}")
            if name not in FUNCTION_RESERVED_NAMES:
                arguments = tuple(
                    unwrap_outer_parentheses(argument)
                    for argument in split_builtin_arguments(arguments_text)
                )
                for argument in arguments:
                    validate_function_expression(argument)
                return Instruction(
                    "call", name, destination, arguments,
                    content.startswith(("web ", "🕸 ")),
                    content.startswith("local "),
                )
    assignment_pattern = FUNCTION_ASSIGN if experimental_functions else ASSIGN
    if assignment := assignment_pattern.fullmatch(content):
        expression = assignment.group(2)
        if experimental_functions:
            function_call = function_call_expression_parts(expression, line_number)
            if function_call is not None:
                name, arguments, negated = function_call
                return Instruction(
                    "call", name, assignment.group(1), arguments,
                    content.startswith(("web ", "🕸 ")),
                    content.startswith("local "),
                    function_call=True,
                    function_negated=negated,
                )
            function_comparison = function_comparison_parts(expression, line_number)
            if function_comparison is not None:
                name, arguments, operator, operand, on_left, negated = function_comparison
                return Instruction(
                    "assign", name, assignment.group(1), arguments=arguments,
                    shared=content.startswith(("web ", "🕸 ")),
                    local=content.startswith("local "),
                    function_call=True,
                    function_comparison_operator=operator,
                    function_comparison_operand=operand,
                    function_comparison_on_left=on_left,
                    function_comparison_negated=negated,
                )
        logical_expression = logical_expression_parts(expression)
        logic = compile_logic(logical_expression, line_number) if logical_expression else ()
        if not logic:
            if predicate := logical_predicate_parts(expression):
                parse_builtin_arguments(predicate[0], predicate[1], line_number)
            else:
                validate_expression(expression, line_number)
        return Instruction(
            "assign", expression, assignment.group(1),
            shared=content.startswith(("web ", "🕸 ")),
            local=experimental_functions and content.startswith("local "),
            logic=logic,
        )
    if experimental_functions:
        branch = conditional_parts(content)
    else:
        conditional = CONDITIONAL.fullmatch(content)
        branch = conditional.groups() if conditional else None
    if branch is not None:
        kind, condition = branch
        if experimental_functions:
            if logical_expression := logical_expression_parts(condition):
                return Instruction(kind, condition, logic=compile_logic(logical_expression, line_number))
            if logical_comparison_not_parts(condition):
                validate_expression(condition, line_number)
                return Instruction(kind, condition)
            if logical_expression_not_parts(condition):
                validate_expression(condition, line_number)
                return Instruction(kind, condition)
            if LOGICAL_NOT.fullmatch(condition):
                validate_expression(condition, line_number)
                return Instruction(kind, condition)
            if predicate := logical_predicate_parts(condition):
                name, arguments_text, _ = predicate
                arguments = parse_builtin_arguments(name, arguments_text, line_number)
                return Instruction(kind, condition, arguments=arguments)
            function_call = function_call_expression_parts(condition, line_number)
            if function_call is not None:
                name, arguments, negated = function_call
                return Instruction(
                    kind, name, arguments=arguments, function_call=True,
                    function_negated=negated,
                )
            if re.fullmatch(rf"(?:{IDENTIFIER}|web +{IDENTIFIER})", condition):
                return Instruction(kind, condition)
        if condition not in ("true", "false"):
            if experimental_functions:
                function_comparison = function_comparison_parts(condition, line_number)
                if function_comparison is not None:
                    name, arguments, operator, operand, on_left, negated = function_comparison
                    return Instruction(
                        kind, name, arguments=arguments, function_call=True,
                        function_comparison_operator=operator,
                        function_comparison_operand=operand,
                        function_comparison_on_left=on_left,
                        function_comparison_negated=negated,
                    )
                comparison = comparison_parts(condition)
                if comparison is None:
                    raise CompileError(f"line {line_number}: unsupported {kind} condition")
                for operand in comparison[0]:
                    validate_expression(operand, line_number)
            else:
                comparison = COMPARISON.fullmatch(condition)
                if comparison is None:
                    raise CompileError(f"line {line_number}: unsupported {kind} condition")
                parse_value(comparison.group(1))
                parse_value(comparison.group(3))
        return Instruction(kind, condition)
    if output_string := CHIRP_STRING.fullmatch(content):
        return Instruction("chirp_string", parse_string(output_string.group(1)))
    output_pattern = FUNCTION_CHIRP if experimental_functions else CHIRP
    if output := output_pattern.fullmatch(content):
        expression = output.group(1)
        if experimental_functions:
            function_call = function_call_expression_parts(expression, line_number)
            if function_call is not None:
                name, arguments, negated = function_call
                return Instruction(
                    "call_chirp", name, arguments=arguments,
                    function_negated=negated,
                )
            if function_comparison := function_comparison_parts(expression, line_number):
                name, arguments, operator, operand, on_left, negated = function_comparison
                return Instruction(
                    "call_chirp", name, arguments=arguments, function_call=True,
                    function_comparison_operator=operator,
                    function_comparison_operand=operand,
                    function_comparison_on_left=on_left,
                    function_comparison_negated=negated,
                )
            if comparison_parts(expression) is not None:
                validate_expression(expression, line_number)
                return Instruction("chirp", expression)
            if expression.startswith("(") and value_expression_parts(expression) is None:
                return Instruction("chirp", expression, logic=compile_logic(expression, line_number))
            if logical_comparison_not_parts(expression):
                validate_expression(expression, line_number)
                return Instruction("chirp", expression)
            if logical_expression_not_parts(expression):
                validate_expression(expression, line_number)
                return Instruction("chirp", expression)
            if LOGICAL_NOT.fullmatch(expression):
                validate_expression(expression, line_number)
                return Instruction("chirp", expression)
            if predicate := logical_predicate_parts(expression):
                name, arguments_text, negated = predicate
                if negated:
                    parse_builtin_arguments(name, arguments_text, line_number)
                    return Instruction("chirp", expression)
            if builtin := value_builtin_call_parts(expression):
                name, arguments_text = builtin
                parse_builtin_arguments(name, arguments_text, line_number)
                return Instruction("chirp", expression)
            if value_expression_parts(expression) is None:
                raise CompileError(f"line {line_number}: unsupported or invalid box [{content}]")
        validate_expression(expression, line_number)
        return Instruction("chirp", expression)
    raise CompileError(f"line {line_number}: unsupported or invalid box [{content}]")


def label_typo_candidate(content: str) -> str | None:
    candidates = [
        label for label in ("true", "false")
        if any(
            content == label[:i] + label[i + 1] + label[i] + label[i + 2:]
            and label[i] != label[i + 1]
            for i in range(len(label) - 1)
        )
    ]
    return candidates[0] if len(candidates) == 1 else None


def command_typo_candidate(content: str, row: int) -> tuple[str, int] | None:
    match = re.match(r" *([A-Za-z_][A-Za-z_0-9]*)", content)
    if match is None:
        return None
    name = match.group(1)
    if len(name) > 6:
        return None
    candidates = []
    for candidate in ("chirp", "while", "start", "if", "end", "web"):
        transposed = any(
            name == candidate[:i] + candidate[i + 1] + candidate[i] + candidate[i + 2:]
            and candidate[i] != candidate[i + 1]
            for i in range(len(candidate) - 1)
        )
        edited = (
            len(name) == len(candidate)
            and sum(a != b for a, b in zip(name, candidate)) == 1
        ) or (
            len(name) + 1 == len(candidate)
            and any(name == candidate[:i] + candidate[i + 1:] for i in range(len(candidate)))
        ) or (
            len(name) == len(candidate) + 1
            and any(candidate == name[:i] + name[i + 1:] for i in range(len(name)))
        )
        if not (transposed or (candidate in ("chirp", "while", "start") and edited)):
            continue
        replacement = content[:match.start(1)] + candidate + content[match.end(1):]
        try:
            parsed = parse_instruction(replacement, row)
        except CompileError:
            continue
        expected = "assign" if candidate == "web" else candidate
        if candidate == "chirp":
            valid = parsed.kind in ("chirp", "chirp_string")
        else:
            valid = parsed.kind == expected
        if valid and (candidate != "web" or replacement[match.start(1) + 3:][:1] == " "):
            candidates.append(candidate)
    if len(candidates) == 1:
        return candidates[0], match.start(1)
    return None


def parse_map(
    lines: list[tuple[int, str]], display_width: DisplayWidthData | None = None,
    *, experimental_functions: bool = False, function_map: bool = False,
) -> ExecutionMap:
    if not lines:
        raise CompileError("missing function execution map" if function_map else "missing execution map")
    boxes: list[tuple[int, int, int, Instruction]] = []
    source_positions: list[tuple[int, int]] = []
    rows = dict(lines)
    uncertain: dict[int, int] = {}
    arrows: dict[tuple[int, int], str] = {}
    wires: dict[tuple[int, int], str] = {}
    cell_sources: dict[tuple[int, int], int] = {}
    source_cells: dict[tuple[int, int], int] = {}
    cell_chars: dict[tuple[int, int], str] = {}
    continuation_cells: dict[tuple[int, int], tuple[int, int]] = {}
    unknown_width_diagnostics: list[Diagnostic] = []
    unknown_width_rows: list[int] = []
    unknown_width_rows_isolated = True
    grid_widths: dict[int, int] = {}

    def diagnostic(position: tuple[int, int], message: str, hint: str = "") -> Diagnostic:
        row, column = position
        source_column = cell_sources.get(
            position, column if display_width is None else len(rows.get(row, "")),
        )
        return Diagnostic(row, source_column + 1, message, hint)

    def source_column_at(position: tuple[int, int]) -> int:
        row, column = position
        return cell_sources.get(
            position, column if display_width is None else len(rows.get(row, "")),
        )

    def error(position: tuple[int, int], message: str, hint: str = "") -> CompileError:
        return CompileError((diagnostic(position, message, hint),))

    for row, line in lines:
        if line.lstrip(" ").startswith("//"):
            grid_widths[row] = len(line)
            continue
        column = 0
        source_column = 0
        while source_column < len(line):
            char = line[source_column]
            if char == " ":
                cell_sources[row, column] = source_column
                source_cells[row, source_column] = column
                cell_chars[row, column] = " "
                column += 1
                source_column += 1
                continue
            if char == "[":
                cell_sources[row, column] = source_column
                source_cells[row, source_column] = column
                cell_chars[row, column] = "["
                match = BOX.match(line, source_column)
                if match is None:
                    raise error(
                        (
                            row,
                            len(line)
                            if _box_is_incomplete_at_line_end(line, source_column)
                            else column,
                        ),
                        "expected an instruction box",
                        "Check matching brackets and string quotes.",
                    )
                try:
                    instruction = parse_instruction(
                        match.group(1), row, experimental_functions=experimental_functions,
                        function_map=function_map,
                    )
                except CompileError as cause:
                    content = match.group(1)
                    if content.strip(" ") in (
                        ("true", "false", "input", "done") if experimental_functions else ("true", "false")
                    ) and content != content.strip(" "):
                        leading = len(content) - len(content.lstrip(" "))
                        offset = 1 if leading else 1 + len(content.rstrip(" "))
                        position_column = column + offset
                        if display_width is not None:
                            cell_sources[row, position_column] = source_column + offset
                        raise error(
                            (row, position_column),
                            "exit labels cannot contain padding spaces",
                            "Remove the spaces around the exit label.",
                        ) from cause
                    candidate = label_typo_candidate(content)
                    if candidate and str(cause).startswith(f"line {row}: unsupported or invalid box "):
                        raise error(
                            (row, column + (1 if display_width is None else 0)),
                            str(cause).removeprefix(f"line {row}: "),
                            f"Guess: this exit label may be a typo for {candidate}.",
                        ) from cause
                    if str(cause).startswith(f"line {row}: unsupported or invalid box "):
                        command_candidate = command_typo_candidate(content, row)
                        if command_candidate:
                            name, offset = command_candidate
                            raise error(
                                (row, column + (1 + offset if display_width is None else 0)),
                                str(cause).removeprefix(f"line {row}: "),
                                f"Guess: this command may be a typo for {name}.",
                            ) from cause
                    raise error(
                        (row, column), str(cause).removeprefix(f"line {row}: "),
                        "Check the box syntax and the prototype's supported instructions.",
                    ) from cause
                token = line[source_column:match.end()]
                if display_width is None:
                    segments = tuple((offset, offset + 1, 1) for offset in range(len(token)))
                else:
                    try:
                        segments = display_width.display_segments(token)
                    except ValueError as cause:
                        points = _format_codepoints(token)
                        unknown_width_diagnostics.append(diagnostic(
                            (row, column),
                            f"cannot determine display width for instruction box ({points}): {cause}",
                            "Use only clusters supported by the experimental Unicode 18.0 width rules.",
                        ))
                        unknown_width_rows.append(row)
                        unknown_width_rows_isolated &= (
                            not line[:source_column].strip(" ")
                            and not line[match.end():].strip(" ")
                        )
                        break
                box_width = sum(width for _, _, width in segments)
                if box_width <= 0:
                    raise error((row, column), "instruction box has no display cells")
                boxes.append((row, column, column + box_width, instruction))
                source_positions.append((source_column, match.end()))
                cell_offset = 0
                for start, end, width in segments:
                    source_start = source_column + start
                    cell_start = column + cell_offset
                    source_cells[row, source_start] = cell_start
                    for cell in range(cell_start, cell_start + width):
                        cell_sources[row, cell] = source_start
                        cell_chars[row, cell] = "["
                        if cell > cell_start:
                            continuation_cells[row, cell] = (
                                cell_start,
                                cell_start + width - 1,
                            )
                    for offset in range(source_start + 1, source_column + end):
                        source_cells[row, offset] = cell_start
                    cell_offset += width
                if display_width is None:
                    for offset in range(source_column, match.end()):
                        if not line[offset].isascii():
                            uncertain.setdefault(row, column + offset - source_column)
                            break
                column += box_width
                source_column = match.end()
                continue
            if char in ARROWS:
                cell_sources[row, column] = source_column
                if display_width is not None and source_column + 1 < len(line):
                    selector = line[source_column + 1]
                    if selector in ("\ufe0e", "\ufe0f"):
                        cluster = line[source_column:source_column + 2]
                        try:
                            display_width.display_segments(cluster)
                        except ValueError as cause:
                            reason = str(cause)
                            if reason.startswith("undefined variation "):
                                points = _format_codepoints(cluster)
                                raise error(
                                    (row, column),
                                    "road symbols must be standalone grapheme clusters; "
                                    f"display column {column + 1}; sequence {points}; {reason}",
                                    "Use a standalone road symbol without a variation selector.",
                                ) from cause
                arrows[row, column] = char
                source_cells[row, source_column] = column
                cell_chars[row, column] = char
            elif char in WIRE_PORTS:
                wires[row, column] = char
                cell_sources[row, column] = source_column
                source_cells[row, source_column] = column
                cell_chars[row, column] = char
            else:
                cell_sources[row, column] = source_column
                if line.startswith("//", source_column):
                    raise error(
                        (row, column), "comments must be on their own line",
                        "Move // and its text to a separate line; comment lines cannot bridge path gaps.",
                    )
                raise error(
                    (row, column), f"unsupported map character {char!r}",
                    "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
                )
            column += 1
            source_column += 1
        cell_sources[row, column] = source_column
        source_cells[row, source_column] = column
        grid_widths[row] = column

    if unknown_width_diagnostics:
        isolated = unknown_width_rows_isolated and all(
            not any(position[0] in (row - 1, row + 1) for position in arrows)
            and not any(position[0] in (row - 1, row + 1) for position in wires)
            for row in unknown_width_rows
        )
        if not isolated:
            raise CompileError(tuple(sorted(
                unknown_width_diagnostics,
                key=lambda item: (item.row, item.offset),
            )))

    def check_column(position: tuple[int, int]) -> None:
        row, column = position
        if row in uncertain and column >= uncertain[row]:
            raise error(
                position, "Unicode cell alignment is not supported at this position",
                "Place this connection before non-ASCII box contents, or use ASCII contents. "
                r"In string literals, use Unicode escapes such as \u{1F577}.",
            )

    def box_at(position: tuple[int, int]) -> int | None:
        row, column = position
        return next(
            (index for index, (y, left, right, _) in enumerate(boxes)
             if row == y and left <= column < right),
            None,
        )

    def step(position: tuple[int, int], direction: tuple[int, int]) -> tuple[int, int]:
        return position[0] + direction[0], position[1] + direction[1]

    def adjacent(position: tuple[int, int], direction: tuple[int, int]) -> tuple[int, int]:
        position = step(position, direction)
        if direction[0] == 0:
            while cell_chars.get(position) == " ":
                row, column = position
                column += direction[1]
                position = row, column
        else:
            check_column(position)
        return position

    incoming: dict[int, list[int]] = {index: [] for index in range(len(boxes))}
    outgoing: dict[int, list[Edge]] = {index: [] for index in range(len(boxes))}
    used_wires: set[tuple[int, int]] = set()
    used_labels: set[int] = set()
    exit_sides: dict[int, set[tuple[int, int]]] = {}
    contacts: set[tuple[int, tuple[int, int]]] = set()
    for row, left, _, instruction in boxes:
        if instruction.kind in BRANCH_LABELS or instruction.kind == "label":
            check_column((row, left))

    def claim_contact(index: int, position: tuple[int, int]) -> None:
        contact = (index, position)
        if contact in contacts:
            row, left, _, _ = boxes[index]
            raise error(
                (row, left), "paths share a box connection cell",
                f"Separate the paths at line {position[0]}, code-point offset "
                f"{source_column_at(position) + 1}.",
            )
        contacts.add(contact)

    def reject_continuation(arrow_position: tuple[int, int], contact_position: tuple[int, int]) -> None:
        continuation = continuation_cells.get(contact_position)
        if continuation is not None:
            row, _ = contact_position
            left, right = continuation
            message = (
                "path connects to the continuation cell of a multi-cell grapheme "
                f"(line {row}, display columns {left + 1}-{right + 1})"
            )
            hint = "Connect the path at the grapheme's first display cell."
            continuation_diagnostic = diagnostic(arrow_position, message, hint)
            if unknown_width_diagnostics:
                raise CompileError(tuple(sorted(
                    [*unknown_width_diagnostics, continuation_diagnostic],
                    key=lambda item: (item.row, item.offset),
                )))
            raise error(
                arrow_position,
                message,
                hint,
            )

    for arrow_position, arrow in arrows.items():
        direction = ARROWS[arrow]
        reverse = (-direction[0], -direction[1])
        target_position = adjacent(arrow_position, direction)
        target = box_at(target_position)
        if target is None:
            source_position = adjacent(arrow_position, reverse)
            missing_source = box_at(source_position) is None and source_position not in wires
            message = "arrow must point into a box"
            if missing_source:
                message += "; source is also missing"
            raise error(
                arrow_position, message,
                "Horizontal arrows allow spaces before boxes; vertical arrows need a box on the adjacent row.",
            )
        reject_continuation(arrow_position, target_position)
        if boxes[target][3].kind == "label":
            raise error(arrow_position, "arrows must point into executable boxes")
        claim_contact(target, step(target_position, reverse))
        position = adjacent(arrow_position, reverse)
        source = box_at(position)
        reject_continuation(arrow_position, position)
        visited: set[tuple[int, int]] = set()
        if direction[0]:
            check_column(arrow_position)
        if source is None:
            check_column(arrow_position)
            if position != step(arrow_position, reverse):
                raise error(
                    arrow_position, "gap between wire and arrow",
                    "The last wire must touch the arrow; spaces are allowed only between horizontal arrows and boxes.",
                )
            while source is None:
                check_column(position)
                if position not in wires:
                    stop_row, stop_column = position
                    stop = (
                        f"Tracing backward stops at line {stop_row}, code-point offset "
                        f"{source_column_at(position) + 1}."
                        if stop_row in rows
                        and 0 <= stop_column <= grid_widths.get(stop_row, len(rows[stop_row]))
                        else "Tracing backward leaves the source map."
                    )
                    raise error(
                        arrow_position, "broken path; expected a wire or source box",
                        stop + " "
                        "Wires must touch with matching ports, including at the source box; spaces are not wires.",
                    )
                if position in visited or position in used_wires:
                    raise error(position, "cyclic or shared wire is not supported")
                visited.add(position)
                ports = WIRE_PORTS[wires[position]]
                entry = (-reverse[0], -reverse[1])
                if entry not in ports:
                    raise error(
                        position, "wire direction does not match path",
                        "Use a corner whose two ports match the incoming and outgoing directions.",
                    )
                reverse = ports[1] if ports[0] == entry else ports[0]
                position = step(position, reverse)
                check_column(position)
                source = box_at(position)
            used_wires.update(visited)
        label = ""
        if boxes[source][3].kind == "label":
            if source in used_labels:
                raise error(position, "exit label is shared by multiple paths")
            used_labels.add(source)
            row, left, right, instruction = boxes[source]
            label = instruction.value
            if reverse[0] and position[1] != left:
                raise error((row, left), "vertical label paths must align with '['")
            if not visited and position != step(arrow_position, (-direction[0], -direction[1])):
                raise error(arrow_position, "gap between exit label and arrow", "Remove spaces after the exit label.")
            boundary = (row, left if reverse[1] <= 0 else right - 1)
            stem = step(boundary, reverse)
            check_column(stem)
            required = "│" if reverse[0] else "─"
            if wires.get(stem) != required or stem in used_wires:
                raise error((row, left), f"exit label requires one adjacent {required} stem")
            used_wires.add(stem)
            position = step(stem, reverse)
            check_column(position)
            owner = box_at(position)
            if owner is None or boxes[owner][3].kind not in BRANCH_LABELS:
                raise error((row, left), "exit label must belong to a while or if box, or an experimental eat box")
            owner_kind = boxes[owner][3].kind
            if label not in BRANCH_LABELS[owner_kind]:
                expected = " or ".join(BRANCH_LABELS[owner_kind])
                raise error((row, left), f"{owner_kind} exit requires a {expected} label")
            source = owner
            sides = exit_sides.setdefault(source, set())
            if reverse in sides:
                raise error((row, left), f"{boxes[source][3].kind} exits must use different sides")
            sides.add(reverse)
        elif boxes[source][3].kind in BRANCH_LABELS:
            row, left, _, _ = boxes[source]
            kind = boxes[source][3].kind
            expected = " or ".join(BRANCH_LABELS[kind])
            raise error((row, left), f"{kind} exit requires a {expected} label")
        claim_contact(source, step(position, (-reverse[0], -reverse[1])))
        outgoing[source].append(Edge(target, label))
        incoming[target].append(source)

    if unknown_width_diagnostics:
        raise CompileError(tuple(sorted(
            unknown_width_diagnostics,
            key=lambda item: (item.row, item.offset),
        )))

    connection_errors: list[Diagnostic] = []
    unused = wires.keys() - used_wires
    while unused:
        first = min(unused)
        pending_wires = [first]
        unused.remove(first)
        while pending_wires:
            position = pending_wires.pop()
            for port in WIRE_PORTS[wires[position]]:
                neighbor = step(position, port)
                if neighbor in unused and (-port[0], -port[1]) in WIRE_PORTS[wires[neighbor]]:
                    unused.remove(neighbor)
                    pending_wires.append(neighbor)
        connection_errors.append(diagnostic(
            first, "wire is not part of a connected path",
            "Connect this wire component to a source box and a destination arrow, or remove it.",
        ))
    start_kind = "function_start" if function_map else "start"
    starts = [index for index, box in enumerate(boxes) if box[3].kind == start_kind]
    ends = [index for index, box in enumerate(boxes) if box[3].kind in (
        ("end", "return", "return_call", "return_comparison")
        if function_map else ("end",)
    )]
    if len(starts) != 1 or not ends:
        positions = [(boxes[index][0], boxes[index][1]) for index in starts]
        if not positions:
            row, line = lines[0]
            positions = [(row, len(line) - len(line.lstrip(" ")))]
        raise CompileError(tuple(
            diagnostic(
                position,
                "function map requires exactly one [function start] and at least one [return] or [end]"
                if function_map else "map requires exactly one [start] and at least one [end]",
            )
            for position in positions
        ))
    seen: set[int] = set()
    pending = [starts[0]]
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(edge.target for edge in outgoing[current])
    warnings = tuple(
        Diagnostic(
            box[0], source_positions[index][0] + 1,
            f"unreachable box: no path from [{'function start' if function_map else 'start'}]",
            "Connect this box to the execution path, or remove it.", "warning",
        )
        for index, box in enumerate(boxes)
        if index not in seen and box[3].kind != "label"
    )
    for index, (row, left, _, instruction) in enumerate(boxes):
        if instruction.kind == "label":
            if index not in used_labels:
                connection_errors.append(diagnostic((row, left), "orphan exit label"))
            continue
        if instruction.kind in BRANCH_LABELS:
            labels = [edge.label for edge in outgoing[index]]
            problems = [
                f"{label} exit {'missing' if labels.count(label) == 0 else 'duplicated'}"
                for label in BRANCH_LABELS[instruction.kind] if labels.count(label) != 1
            ]
            if problems:
                connection_errors.append(diagnostic((row, left), "; ".join(problems)))
            maximum = 2 if instruction.kind == "while" else 1
            if len(incoming[index]) > maximum:
                connection_errors.append(diagnostic(
                    (row, left),
                    f"{instruction.kind} accepts at most {maximum} input paths; got {len(incoming[index])}",
                ))
            continue
        if function_map and instruction.kind == "start":
            connection_errors.append(diagnostic((row, left), "[start] is only available in the main map"))
        expected_in = 0 if instruction.kind == start_kind else 1
        expected_out = 0 if instruction.kind in (
            "end", "return", "return_call", "return_comparison",
        ) else 1
        for kind, expected, actual in (
            ("input", expected_in, len(incoming[index])),
            ("output", expected_out, len(outgoing[index])),
        ):
            if actual != expected and not (kind == "input" and actual == 0 and expected == 1):
                hint = "Check arrow directions and connections; paths cannot branch or merge here."
                connection_errors.append(diagnostic(
                    (row, left),
                    f"[{instruction.kind}] requires {expected} {kind} paths; got {actual}",
                    hint,
                ))
    if connection_errors:
        raise CompileError(
            tuple(sorted(connection_errors, key=lambda item: (item.row, item.offset))),
            warnings=warnings,
        )
    # Removing caffeine-consuming edges must leave an acyclic graph.
    finished: set[int] = set()
    cycle_errors: list[Diagnostic] = []
    reported: set[int] = set()
    for index in range(len(boxes)):
        if index in finished:
            continue
        trail = {index: 0}
        path = [index]
        stack = [(index, iter(outgoing[index]))]
        while stack:
            cursor, edges = stack[-1]
            edge = next(edges, None)
            if edge is None:
                stack.pop()
                path.pop()
                del trail[cursor]
                finished.add(cursor)
                continue
            if boxes[cursor][3].kind == "while" and edge.label == "true":
                continue
            target = edge.target
            if target in trail:
                first = min(path[trail[target]:], key=lambda node: boxes[node][:2])
                if first not in reported:
                    reported.add(first)
                    row, left, _, _ = boxes[first]
                    cycle_errors.append(diagnostic(
                        (row, left),
                        "non-caffeine-consuming cycle; graph must be acyclic after removing while true exits",
                    ))
            elif target not in finished:
                trail[target] = len(path)
                path.append(target)
                stack.append((target, iter(outgoing[target])))
    if cycle_errors:
        raise CompileError(tuple(cycle_errors), warnings=warnings)
    return ExecutionMap(
        tuple(box[3] for box in boxes),
        tuple(tuple(outgoing[index]) for index in range(len(boxes))),
        tuple((box[0], source_positions[index][0] + 1) for index, box in enumerate(boxes)),
        starts[0],
        tuple(source_positions[index][1] for index, box in enumerate(boxes)),
        warnings,
    )


def normalize_source_text(source: str) -> str:
    """Accept a leading BOM and CRLF, but reject lone CR/other control characters later."""
    if source.startswith("\ufeff"):
        source = source[1:]
    return source.replace("\r\n", "\n")

def compile_source(
    source: str, *, coordinate_mode: str = "legacy", experimental_functions: bool = False,
) -> Program:
    if coordinate_mode not in ("legacy", "display"):
        raise CompileError("coordinate mode must be legacy or display")
    source = normalize_source_text(source)
    for character in source:
        codepoint = ord(character)
        if (codepoint < 32 and character != "\n") or 127 <= codepoint <= 159:
            raise CompileError(f"unsupported control character U+{codepoint:04X}")
        if codepoint in (0x2028, 0x2029, 0xFEFF):
            raise CompileError(f"prohibited character U+{codepoint:04X}")
    lines = source.split("\n")
    for row, line in enumerate(lines, 1):
        declaration = re.match(r" *(weave|publish|function)(?= |$)", line)
        if declaration is not None and (
            not experimental_functions or declaration.group(1) != "function"
        ):
            raise CompileError((Diagnostic(
                row, declaration.start(1) + 1,
                f"{declaration.group(1)} declarations are not supported by this CLI",
                "Modules and user-defined functions are not implemented; use a single execution map.",
            ),))
    if not lines:
        raise CompileError("missing caffeine declaration")
    declaration = CONFIG.fullmatch(lines[0])
    if declaration is None:
        raise CompileError("line 1: expected [☕ = integer] declaration")
    caffeine_text = declaration.group(1).lstrip("0") or "0"
    if len(caffeine_text) > 5 or int(caffeine_text) > 10000:
        raise CompileError("line 1: caffeine must be between 0 and 10000")
    caffeine = int(caffeine_text)
    if experimental_functions:
        return compile_functions(lines, caffeine, coordinate_mode)
    map_lines = list(enumerate(lines[1:], 2))
    while map_lines and (
        not map_lines[0][1].strip(" ") or map_lines[0][1].lstrip(" ").startswith("//")
    ):
        map_lines.pop(0)
    while map_lines and (
        not map_lines[-1][1].strip(" ") or map_lines[-1][1].lstrip(" ").startswith("//")
    ):
        map_lines.pop()
    if not map_lines:
        raise CompileError("missing execution map")
    display_width = load_display_width_data() if coordinate_mode == "display" else None
    execution_map = parse_map(map_lines, display_width)
    for index, instruction in enumerate(execution_map.instructions):
        if instruction.name in RESERVED_VARIABLE_NAMES:
            raise CompileError((Diagnostic(
                *execution_map.positions[index], f"reserved variable name: {instruction.name}",
            ),))
    return Program(caffeine, execution_map, tuple(lines), coordinate_mode)


def compile_functions(lines: list[str], caffeine: int, coordinate_mode: str) -> Program:
    definitions: list[tuple[
        int, str, tuple[str, ...], bool, tuple[str, ...], tuple[tuple[int, int], ...],
        list[tuple[int, str]],
    ]] = []
    main_lines: list[tuple[int, str]] = []
    current_lines = main_lines
    main_started = False

    def fail(row: int, message: str) -> CompileError:
        return CompileError((Diagnostic(row, 1, message),))

    for row, line in enumerate(lines[1:], 2):
        trimmed = line.lstrip(" ")
        if trimmed.startswith("function ") or trimmed == "function":
            if main_started:
                raise fail(row, "function definitions must precede the main execution map")
            declaration = FUNCTION_DECLARATION.fullmatch(line)
            if declaration is None:
                raise fail(row, "expected function name(parameters) with optional returns")
            name, parameter_text, returns = declaration.groups()
            parameter_names: list[str] = []
            defaults: list[str] = []
            default_positions: list[tuple[int, int]] = []
            offset = declaration.start(2) + 1
            search_position = 0
            for part in split_builtin_arguments(parameter_text):
                part_start = parameter_text.find(part, search_position)
                parameter = FUNCTION_PARAMETER.fullmatch(part)
                if parameter is None:
                    raise fail(row, "invalid or reserved function or parameter name; expected a supported default expression")
                parameter_name, default = parameter.groups()
                if default is None and any(defaults):
                    raise fail(row, "default parameters must follow required parameters")
                parameter_names.append(parameter_name)
                defaults.append(default or "")
                default_positions.append((
                    row, offset + part_start + (parameter.start(2) if default is not None else 0),
                ))
                search_position = part_start + len(part) + 1
            parameters = tuple(parameter_names)
            if name in FUNCTION_RESERVED_NAMES or any(
                re.fullmatch(IDENTIFIER, parameter) is None or parameter in FUNCTION_RESERVED_NAMES
                for parameter in parameters
            ):
                raise fail(row, "invalid or reserved function or parameter name")
            if len(set(parameters)) != len(parameters):
                raise fail(row, "duplicate function parameter")
            for index, expression in enumerate(defaults):
                try:
                    operands = value_expression_leaf_operands(expression) if expression else ()
                except CompileError as error:
                    raise CompileError((Diagnostic(
                        *default_positions[index],
                        f"invalid or reserved function or parameter name; expected a supported default expression: {error}",
                    ),)) from error
                for value in operands:
                    if value in parameters[index:]:
                        raise CompileError((Diagnostic(
                            *default_positions[index],
                            f"default value for {parameters[index]} cannot reference current or later parameter: {value}",
                        ),))
                try:
                    if expression:
                        if any(
                            value_builtin_call_parts(value) is not None
                            or value_builtin_call_parts(unwrap_outer_parentheses(value)) is not None
                            for value in operands
                        ):
                            raise CompileError("default expressions cannot contain builtin calls")
                        validate_function_expression(expression)
                except CompileError as error:
                    raise CompileError((Diagnostic(
                        *default_positions[index],
                        f"invalid or reserved function or parameter name; expected a supported default expression: {error}",
                    ),)) from error
            if any(definition[1] == name for definition in definitions):
                raise fail(row, f"duplicate function definition: {name}")
            if not definitions and any(text.strip(" ") and not text.lstrip(" ").startswith("//") for _, text in main_lines):
                raise fail(row, "function definitions must precede the main execution map")
            current_lines = []
            definitions.append((
                row, name, parameters, bool(returns), tuple(defaults), tuple(default_positions), current_lines,
            ))
        elif trimmed.startswith("[start]"):
            main_started = True
            current_lines = main_lines
            current_lines.append((row, line))
        else:
            if not definitions and trimmed and not trimmed.startswith("//"):
                main_started = True
            current_lines.append((row, line))

    display_width = load_display_width_data() if coordinate_mode == "display" else None
    functions: list[Function] = []
    for row, name, parameters, returns, defaults, default_positions, body in definitions:
        if not any(text.strip(" ") and not text.lstrip(" ").startswith("//") for _, text in body):
            raise fail(row, f"missing execution map for function {name}")
        execution_map = parse_map(
            body, display_width, experimental_functions=True, function_map=True,
        )
        for index, instruction in enumerate(execution_map.instructions):
            if (
                instruction.kind in ("return", "return_call", "return_comparison")
                and bool(instruction.value) != returns
            ) or (
                returns and instruction.kind == "end"
            ):
                position = execution_map.positions[index]
                raise CompileError((Diagnostic(
                    *position, f"function {name} requires {'a value on every return' if returns else 'a return without a value'}",
                ),))
        functions.append(Function(name, parameters, returns, execution_map, defaults, default_positions))
    if not any(text.strip(" ") and not text.lstrip(" ").startswith("//") for _, text in main_lines):
        raise CompileError("missing main execution map")
    execution_map = parse_map(main_lines, display_width, experimental_functions=True)
    by_name = {function.name: function for function in functions}
    for compiled_map, parameters in (
        (execution_map, ()), *((function.execution_map, function.parameters) for function in functions),
    ):
        declared_locals: set[str] = set()
        for index, instruction in enumerate(compiled_map.instructions):
            if instruction.name in VALUE_BUILTINS | {"true", "false"}:
                raise CompileError((Diagnostic(
                    *compiled_map.positions[index], f"reserved variable name: {instruction.name}",
                ),))
            if instruction.name in ALIAS_RESERVED_NAMES and not instruction.local:
                raise CompileError((Diagnostic(
                    *compiled_map.positions[index], f"reserved variable name: {instruction.name}",
                ),))
            if instruction.local:
                if instruction.name in declared_locals:
                    raise CompileError((Diagnostic(
                        *compiled_map.positions[index], f"duplicate local declaration: {instruction.name}",
                    ),))
                if instruction.name in parameters or instruction.name in FUNCTION_RESERVED_NAMES:
                    raise CompileError((Diagnostic(
                        *compiled_map.positions[index], f"local name conflicts with a parameter or reserved name: {instruction.name}",
                    ),))
                declared_locals.add(instruction.name)
            if (
                instruction.kind not in (
                    "call", "call_chirp", "return_call", "return_comparison",
                )
                and not instruction.function_call
            ):
                continue
            function = by_name.get(instruction.value)
            message = ""
            if function is None:
                message = f"undefined function: {instruction.value}"
            elif not function.required_arguments <= len(instruction.arguments) <= len(function.parameters):
                expected = str(len(function.parameters))
                if function.required_arguments != len(function.parameters):
                    expected = f"{function.required_arguments} to {len(function.parameters)}"
                message = f"function {function.name} expects {expected} arguments; got {len(instruction.arguments)}"
            elif (
                instruction.name or instruction.kind in (
                    "call_chirp", "return_call", "return_comparison",
                )
                or instruction.function_call
            ) and not function.returns:
                message = f"function {function.name} does not return a value"
            if message:
                raise CompileError((Diagnostic(*compiled_map.positions[index], message),))
    shared_names = {
        instruction.name for instruction in execution_map.instructions
        if instruction.kind in ("assign", "call", "eat", "value_builtin") and instruction.name
        and instruction.name not in execution_map.local_names
    }
    for function in functions:
        for expression in function.defaults:
            shared_names.update(SHARED_REFERENCE.findall(expression))
    for compiled_map in (execution_map, *(function.execution_map for function in functions)):
        for instruction in compiled_map.instructions:
            if instruction.shared:
                shared_names.add(instruction.name)
            if instruction.arguments:
                expressions = instruction.arguments
            elif instruction.kind in (
                "assign", "if", "while", "chirp", "return", "return_comparison",
            ):
                expressions = (instruction.value,)
            else:
                expressions = ()
            if instruction.function_comparison_operator:
                expressions += (instruction.function_comparison_operand,)
            for expression in expressions:
                shared_names.update(SHARED_REFERENCE.findall(STRING_TOKEN.sub("", expression)))
    functions = [
        replace(function, execution_map=replace(
            function.execution_map,
            automatic_local_names=frozenset(
                instruction.name for instruction in function.execution_map.instructions
                if instruction.kind in ("assign", "call", "eat", "value_builtin") and instruction.name
                and not instruction.shared and not instruction.local
            ) - shared_names - set(function.parameters) - function.execution_map.local_names,
        ))
        for function in functions
    ]
    return Program(caffeine, execution_map, tuple(lines), coordinate_mode, tuple(functions), True)


def show_spidercam(
    program: Program, current: int, step: int, caffeine: int,
    variables: dict[str, RuntimeValue], observation: TextIO,
    *, safe_display_notice: bool = False, display_mode_notice: bool = False,
    active_map: ExecutionMap | None = None, function_name: str = "",
) -> None:
    execution_map = active_map if active_map is not None else program.execution_map
    row, column = execution_map.positions[current]
    status = "finished" if execution_map.instructions[current].kind == "end" and not function_name else "before"
    frame = [
        f"[SpiderCam step={step} {status} line={row} offset={column} caffeine={caffeine}]",
    ]
    if function_name:
        frame.append(f"function: {safe_display(function_name)}")
    if safe_display_notice:
        frame.append(
            "[SpiderCam] Note: source characters are escaped for safe display; "
            "program output is unchanged and may contain terminal control characters."
        )
    if display_mode_notice:
        frame.append(
            "[SpiderCam] Note: display coordinates use experimental width data; "
            "terminal rendering may differ and source positions remain code-point based."
        )
    frame.append(
        "variables: {" + ", ".join(
            f"{safe_display(name)}={safe_display(format_runtime_value(value))}"
            for name, value in sorted(variables.items())
        ) + "}"
    )
    for number, line in enumerate(program.source_lines, 1):
        if number == row:
            end = execution_map.end_columns[current]
            line = line[:column - 1] + ">>" + line[column - 1:end] + "<<" + line[end:]
        frame.append(f"{number:4} | {safe_display(line)}")
    try:
        print("\n".join(frame) + "\n", file=observation, flush=True)
    except (OSError, UnicodeError) as error:
        raise RuntimeError_(
            f"SpiderCam output failed; some observation may already have been written: {error}"
        ) from error


def wait_for_spidercam(step_input: TextIO, observation: TextIO) -> None:
    while True:
        try:
            print("[SpiderCam] Enter: next box; q: stop", file=observation, flush=True)
            command = step_input.readline()
            if command == "":
                raise ExecutionInterrupted("SpiderCam interrupted: end of control input")
            command = command.rstrip("\r\n")
            if command == "":
                return
            if command == "q":
                raise ExecutionInterrupted("SpiderCam interrupted by user")
            print("[SpiderCam] Unknown command; press Enter or type q.", file=observation, flush=True)
        except (OSError, UnicodeError) as error:
            raise RuntimeError_(f"SpiderCam control I/O failed: {error}") from error


def execute(
    program: Program, output: TextIO, *, observation: TextIO | None = None,
    step_input: TextIO | None = None, input_stream: TextIO | None = None,
) -> int:
    if step_input is not None and observation is None:
        raise ValueError("SpiderCam stepping requires an observation stream")
    if program.uses_input and step_input is not None and input_stream is step_input:
        raise ValueError("program input and SpiderCam control require separate streams")
    variables: dict[str, RuntimeValue] = {}
    parameters: dict[str, RuntimeValue] = {}
    local_values: dict[str, RuntimeValue] = {}
    functions = {function.name: function for function in program.functions}
    call_stack: list[tuple[
        ExecutionMap, int, dict[str, RuntimeValue], dict[str, RuntimeValue], str, Instruction,
    ]] = []
    function_name = ""
    default_position: tuple[int, int] | None = None
    default_parameter_name = ""
    caffeine = program.caffeine
    arithmetic = Context(prec=34, rounding=ROUND_HALF_EVEN)
    input_ended = False

    def value_of(value: str, shared_name: str = "", initializing_local: str = "") -> RuntimeValue:
        if program.experimental_functions and value.startswith('"'):
            return parse_string(value)
        if program.experimental_functions and value in ("true", "false"):
            return value == "true"
        if value.isascii() and value.isdigit():
            return int(value.lstrip("0") or "0")
        explicitly_shared = (
            value.startswith("web ") or value == shared_name
            or (value == initializing_local and value not in local_values)
        )
        if value.startswith("web "):
            value = value[3:].lstrip(" ")
        if not explicitly_shared and value in parameters:
            return parameters[value]
        if not explicitly_shared and value in local_names and value in local_values:
            return local_values[value]
        missing_local = not explicitly_shared and value in local_names
        if missing_local or value not in variables:
            row, column = default_position if default_position is not None else execution_map.positions[current]
            message = f"undefined variable: {value}"
            hint = (
                f"Assign {value} before reading it on this execution path, and check its spelling. "
                "A later or unreachable assignment does not initialize it."
            )
            if explicitly_shared:
                hint += " This reference requires an initialized shared variable; a function parameter does not initialize it."
            if missing_local:
                hint += f" Local variable {value} has not been initialized; "
                if value in execution_map.automatic_local_names:
                    hint += "its name is local throughout this function call."
                else:
                    hint += "its declaration shadows the shared variable throughout this map."
            if initializing_local:
                hint += f" This read occurred while evaluating the initial value of local {initializing_local}."
            if default_position is not None:
                hint += f" This read occurred while evaluating the default value of parameter {default_parameter_name} in function {function_name}."
            names = variables.keys() if explicitly_shared else (
                (variables.keys() - local_names) | parameters.keys() | local_values.keys()
            )
            candidates = get_close_matches(value, sorted(names), n=3, cutoff=0.8)
            if candidates:
                hint += " Did you mean: " + ", ".join(candidates) + "?"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                row, column, message, hint,
            ))
        return variables[value]

    def boolean_value(value: RuntimeValue, message: str) -> bool:
        if isinstance(value, bool):
            return value
        raise RuntimeError_(message, diagnostic=Diagnostic(*execution_map.positions[current], message))

    def condition_target(kind: str, condition: bool, position: int) -> int:
        nonlocal caffeine
        if condition and kind == "while":
            if caffeine == 0:
                row, column = execution_map.positions[position]
                message = "caffeine exhausted before while body"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    row, column, message,
                    "Remaining caffeine: 0; this condition is true, but its body has not been entered. "
                    "Review the loop condition and updates, or increase the initial [☕ = integer] "
                    "within 0..10000 if more iterations are intended. All loops share the same supply.",
                ))
            caffeine -= 1
        label = "true" if condition else "false"
        return next(edge.target for edge in execution_map.outgoing[position] if edge.label == label)

    def numeric_value(value: RuntimeValue, message: str) -> int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        position = default_position if default_position is not None else execution_map.positions[current]
        hint = "Use toNumber explicitly for supported integer text; booleans are not numeric values."
        if default_position is not None:
            hint += f" This read occurred while evaluating the default value of parameter {default_parameter_name} in function {function_name}."
        raise RuntimeError_(message, diagnostic=Diagnostic(
            *position, message, hint,
        ))

    def function_value(value: RuntimeValue, message: str) -> RuntimeValue:
        if isinstance(value, (str, int, bool)):
            return value
        position = default_position if default_position is not None else execution_map.positions[current]
        hint = "Function arguments, returns, and defaults support numbers, strings, and booleans."
        if default_position is not None:
            hint += f" This value occurred while evaluating the default of parameter {default_parameter_name} in function {function_name}."
        raise RuntimeError_(message, diagnostic=Diagnostic(*position, message, hint))

    def compare_values(
        left: RuntimeValue, operator: str, right: RuntimeValue, *, context: str,
    ) -> bool:
        if program.experimental_functions and operator in ("==", "!="):
            equal = type(left) is type(right) and left == right
            return equal if operator == "==" else not equal
        if program.experimental_functions and isinstance(left, str) and isinstance(right, str):
            order = (left > right) - (left < right)
        else:
            message = f"{context} requires a numeric value"
            if program.experimental_functions:
                message += " or two strings"
            left_number = numeric_value(left, message)
            right_number = numeric_value(right, message)
            order = (left_number > right_number) - (left_number < right_number)
        return {
            "<": order < 0, "<=": order <= 0,
            ">": order > 0, ">=": order >= 0,
            "==": order == 0, "!=": order != 0,
        }[operator]

    def comparison_value(
        comparison: re.Match[str], shared_name: str = "", initializing_local: str = "",
        *, context: str = "condition",
    ) -> bool:
        left = expression_value(comparison.group(1), shared_name, initializing_local)
        right = expression_value(comparison.group(3), shared_name, initializing_local)
        return compare_values(left, comparison.group(2), right, context=context)

    def comparison_chain_value(
        parts: tuple[tuple[str, ...], tuple[str, ...]],
        shared_name: str = "", initializing_local: str = "",
        *, context: str = "condition",
    ) -> bool:
        operands, operators = parts
        left = expression_value(operands[0], shared_name, initializing_local)
        for operator, operand in zip(operators, operands[1:]):
            right = expression_value(operand, shared_name, initializing_local)
            if not compare_values(left, operator, right, context=context):
                return False
            left = right
        return True

    def expression_operand_value(
        operand: str, shared_name: str = "", initializing_local: str = "",
    ) -> RuntimeValue:
        builtin = value_builtin_call_parts(operand)
        if program.experimental_functions and builtin is None:
            builtin = value_builtin_call_parts(unwrap_outer_parentheses(operand))
        if program.experimental_functions and builtin is not None:
            return builtin_value(
                builtin[0], split_builtin_arguments(builtin[1]), shared_name, initializing_local,
            )
        return value_of(operand, shared_name, initializing_local)

    def expression_value(
        expression: str, shared_name: str = "", initializing_local: str = "",
    ) -> RuntimeValue:
        if program.experimental_functions and (builtin := value_builtin_call_parts(expression)):
            name, arguments_text = builtin
            return builtin_value(
                name, split_builtin_arguments(arguments_text), shared_name, initializing_local,
            )
        if program.experimental_functions and (predicate := logical_predicate_parts(expression)):
            name, arguments_text, negated = predicate
            result = boolean_value(
                builtin_value(
                    name, split_builtin_arguments(arguments_text), shared_name, initializing_local,
                ),
                "logical not requires a boolean value",
            )
            return not result if negated else result
        if program.experimental_functions and (
            negated_comparison := logical_comparison_not_parts(expression)
        ):
            comparison = comparison_parts(negated_comparison)
            assert comparison is not None
            return not comparison_chain_value(
                comparison, shared_name, initializing_local, context="comparison",
            )
        if program.experimental_functions and (
            negated_logic := logical_expression_not_parts(expression)
        ):
            return not logic_value(Instruction(
                "assign",
                name=shared_name or initializing_local,
                shared=bool(shared_name),
                local=bool(initializing_local),
                logic=compile_logic(negated_logic, 0),
            ))
        if program.experimental_functions and (negation := LOGICAL_NOT.fullmatch(expression)):
            return not boolean_value(
                value_of(negation.group(1), shared_name, initializing_local),
                "logical not requires a boolean value",
            )
        if program.experimental_functions and (comparison := comparison_parts(expression)):
            return comparison_chain_value(
                comparison, shared_name, initializing_local, context="comparison",
            )
        if program.experimental_functions and (
            logical_expression := logical_expression_parts(expression)
        ):
            return logic_value(Instruction(
                "assign",
                name=shared_name or initializing_local,
                shared=bool(shared_name),
                local=bool(initializing_local),
                logic=compile_logic(logical_expression, 0),
            ))
        def add_values(left: RuntimeValue | None, right: RuntimeValue) -> RuntimeValue:
            if left is None:
                return right
            if program.experimental_functions and isinstance(left, str) and isinstance(right, str):
                return left + right
            return int(
                arithmetic.add(
                    Decimal(numeric_value(left, "addition requires numeric values or two strings")),
                    Decimal(numeric_value(right, "addition requires numeric values or two strings")),
                )
            )

        frames: list[tuple[tuple[str, ...], int, RuntimeValue | None]] = [
            (expression_operands(expression), 0, None),
        ]
        completed: RuntimeValue | None = None
        while frames:
            if completed is not None:
                operands, index, result = frames[-1]
                frames[-1] = (operands, index, add_values(result, completed))
                completed = None
                continue
            operands, index, result = frames[-1]
            if index == len(operands):
                frames.pop()
                completed = result
                continue
            operand = operands[index]
            frames[-1] = (operands, index + 1, result)
            unwrapped = unwrap_outer_parentheses(operand)
            if unwrapped != operand and _has_top_level_addition(unwrapped):
                frames.append((expression_operands(unwrapped), 0, None))
            else:
                completed = expression_operand_value(
                    operand, shared_name, initializing_local,
                )
        if completed is None:
            raise CompileError("unsupported or invalid expression")
        return completed

    def logic_value(instruction: Instruction) -> bool:
        shared = instruction.name if instruction.shared else ""
        local = instruction.name if instruction.local else ""
        index = 0
        result: RuntimeValue = False
        while index < len(instruction.logic):
            token, target = instruction.logic[index]
            if target is not None:
                result = boolean_value(result, f"logical {token} requires a boolean value")
                if target and result == (token == "||"):
                    index = target
                    continue
            else:
                if predicate := logical_predicate_parts(token):
                    name, arguments_text, negated = predicate
                    result = builtin_value(
                        name, split_builtin_arguments(arguments_text), shared, local,
                    )
                    if negated:
                        result = not boolean_value(result, "logical not requires a boolean value")
                else:
                    result = expression_value(token, shared, local)
            index += 1
        return boolean_value(result, "condition requires a boolean value")

    def string_value(value: RuntimeValue, message: str) -> str:
        if isinstance(value, str):
            return value
        raise RuntimeError_(message, diagnostic=Diagnostic(
            *execution_map.positions[current], message,
            "Use toString in a separate box to convert numbers or booleans explicitly.",
        ))

    def builtin_value(
        name: str, arguments: tuple[str, ...], shared_name: str = "", initializing_local: str = "",
    ) -> RuntimeValue:
        arguments = tuple(unwrap_outer_parentheses(argument) for argument in arguments)
        value = expression_value(arguments[0], shared_name, initializing_local)
        if name in ("containsText", "startsWith", "endsWith", "findText", "findTextLast"):
            text = string_value(value, f"{name} requires two strings")
            part = string_value(
                expression_value(arguments[1], shared_name, initializing_local),
                f"{name} requires two strings",
            )
            if name == "startsWith":
                return text.startswith(part)
            if name == "endsWith":
                return text.endswith(part)
            if name == "findText":
                return text.find(part)
            if name == "findTextLast":
                return text.rfind(part)
            return part in text
        if name == "replace":
            text = string_value(value, "replace requires three strings")
            old = string_value(
                expression_value(arguments[1], shared_name, initializing_local),
                "replace requires three strings",
            )
            if not old:
                message = "replace old must not be empty"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Provide a nonempty string to replace. An empty replacement string is allowed for deletion.",
                ))
            replacement = string_value(
                expression_value(arguments[2], shared_name, initializing_local),
                "replace requires three strings",
            )
            return text.replace(old, replacement)
        if name == "substring":
            text = string_value(value, "substring requires a string as its first argument")
            indices: list[int] = []
            for label, argument in zip(("start", "end"), arguments[1:]):
                index = numeric_value(
                    expression_value(argument, shared_name, initializing_local),
                    f"substring {label} requires an integer",
                )
                if index < 0:
                    message = f"substring {label} must be nonnegative"
                    raise RuntimeError_(message, diagnostic=Diagnostic(
                        *execution_map.positions[current], message,
                        "Start is included and end is excluded. Indices beyond the string length "
                        "are clamped to its length; negative indices are not supported.",
                    ))
                indices.append(index)
            return text[indices[0]:indices[1]]
        if name == "toString":
            return to_string_value(value)
        if name in ("trim", "length"):
            text = string_value(value, f"{name} requires a string")
            return text.strip(TRIM_WHITE_SPACE) if name == "trim" else len(text)
        if name == "toNumber":
            converted = convert_integer(value)
            if converted is None:
                message = "toNumber requires a number or supported integer text"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Integer text must use ASCII digits, an optional leading sign, no leading zeros "
                    "except 0, and at most 34 digits. Whitespace, decimals and exponents are not supported.",
                ))
            return converted
        if name == "canConvertToNumber":
            return convert_integer(value) is not None
        raise RuntimeError_(f"invalid compiled value builtin: {name}")

    def assign_value(instruction: Instruction, value: RuntimeValue) -> None:
        if instruction.name in local_names and not instruction.shared:
            local_values[instruction.name] = value
        elif instruction.name in parameters and not instruction.shared:
            parameters[instruction.name] = value
        else:
            variables[instruction.name] = value

    execution_map = program.execution_map
    local_names = execution_map.local_names
    current = execution_map.start
    step = 0
    safe_display_notice_pending = observation is not None and any(
        _escape_external_content(line)[1] for line in program.source_lines
    )
    display_mode_notice_pending = (
        observation is not None and program.coordinate_mode == "display"
    )
    while True:
        instruction = execution_map.instructions[current]
        edges = execution_map.outgoing[current]
        if observation is not None:
            step += 1
            show_spidercam(
                program,
                current,
                step,
                caffeine,
                {name: value for name, value in variables.items() if name not in local_names}
                | parameters | local_values,
                observation,
                safe_display_notice=safe_display_notice_pending,
                display_mode_notice=display_mode_notice_pending,
                active_map=execution_map,
                function_name=function_name,
            )
            safe_display_notice_pending = False
            display_mode_notice_pending = False
        if instruction.kind == "end" and not call_stack:
            return caffeine
        if step_input is not None and observation is not None and instruction.kind != "end":
            wait_for_spidercam(step_input, observation)
        if instruction.kind in ("return", "end"):
            returned = function_value(
                expression_value(instruction.value), "function return requires a number, string, or boolean",
            ) if instruction.value else None
            execution_map, current, parameters, local_values, function_name, caller = call_stack.pop()
            local_names = execution_map.local_names
            while caller.kind in ("return_call", "return_comparison"):
                if returned is None:
                    raise RuntimeError_("compiled return call did not return a value")
                if caller.function_comparison_operator:
                    if caller.function_comparison_on_left:
                        left = returned
                        right = expression_value(caller.function_comparison_operand)
                    else:
                        if caller.function_comparison_value is None:
                            raise RuntimeError_("compiled return comparison was not prepared")
                        left, right = caller.function_comparison_value, returned
                    returned = compare_values(
                        left, caller.function_comparison_operator, right, context="comparison",
                    )
                    if caller.function_comparison_negated:
                        returned = not returned
                elif caller.function_negated:
                    returned = not boolean_value(
                        returned, "logical not requires a boolean value",
                    )
                if not call_stack:
                    raise RuntimeError_("compiled return call has no caller")
                execution_map, current, parameters, local_values, function_name, caller = (
                    call_stack.pop()
                )
                local_names = execution_map.local_names
            if caller.function_comparison_operator:
                if returned is None:
                    raise RuntimeError_("compiled function did not return a value")
                if caller.function_comparison_on_left:
                    left, right = returned, expression_value(caller.function_comparison_operand)
                else:
                    if caller.function_comparison_value is None:
                        raise RuntimeError_("compiled function comparison was not prepared")
                    left, right = caller.function_comparison_value, returned
                context = "comparison" if caller.kind in ("assign", "call_chirp") else "condition"
                condition = compare_values(
                    left, caller.function_comparison_operator, right, context=context,
                )
                if caller.function_comparison_negated:
                    condition = not condition
                if caller.name:
                    assign_value(caller, condition)
                elif caller.kind == "call_chirp":
                    try:
                        print(format_runtime_value(condition), file=output, flush=True)
                    except (OSError, UnicodeError) as error:
                        if __name__ == "__main__" and output is sys.stdout:
                            sys.stdout = io.StringIO()
                        raise RuntimeError_(
                            f"output failed; some output may already have been written: {error}"
                        ) from error
                else:
                    current = condition_target(caller.kind, condition, current)
                    continue
            elif caller.name:
                if returned is None:
                    raise RuntimeError_("compiled function did not return a value")
                if caller.function_negated:
                    returned = not boolean_value(
                        returned, "logical not requires a boolean value",
                    )
                assign_value(caller, returned)
            elif caller.kind == "call_chirp":
                if returned is None:
                    raise RuntimeError_("compiled function did not return a value")
                if caller.function_negated:
                    returned = not boolean_value(
                        returned, "logical not requires a boolean value",
                    )
                try:
                    print(format_runtime_value(returned), file=output, flush=True)
                except (OSError, UnicodeError) as error:
                    if __name__ == "__main__" and output is sys.stdout:
                        sys.stdout = io.StringIO()
                    raise RuntimeError_(
                        f"output failed; some output may already have been written: {error}"
                    ) from error
            elif caller.function_call:
                if returned is None:
                    raise RuntimeError_("compiled condition function did not return a value")
                condition = boolean_value(returned, "condition requires a boolean value")
                if caller.function_negated:
                    condition = not condition
                current = condition_target(caller.kind, condition, current)
                continue
            current = execution_map.outgoing[current][0].target
            continue
        if instruction.kind in (
            "call", "call_chirp", "return_call", "return_comparison",
        ) or instruction.function_call:
            if len(call_stack) >= MAX_CALL_DEPTH:
                message = f"function call depth exceeds {MAX_CALL_DEPTH}"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                ))
            caller = instruction
            if (
                instruction.function_comparison_operator
                and not instruction.function_comparison_on_left
            ):
                caller = replace(
                    instruction,
                    function_comparison_value=expression_value(
                        instruction.function_comparison_operand,
                    ),
                )
            arguments = [
                function_value(expression_value(
                    argument, instruction.name if instruction.shared else "",
                    instruction.name if instruction.local else "",
                ), "function argument requires a number, string, or boolean")
                for argument in instruction.arguments
            ]
            function = functions[instruction.value]
            call_stack.append((execution_map, current, parameters, local_values, function_name, caller))
            parameters = dict(zip(function.parameters, arguments))
            local_values = {}
            function_name = function.name
            execution_map = function.execution_map
            local_names = frozenset()
            current = execution_map.start
            for index in range(len(arguments), len(function.parameters)):
                default_position = function.default_positions[index]
                default_parameter_name = function.parameters[index]
                parameters[default_parameter_name] = function_value(
                    expression_value(function.defaults[index]),
                    "parameter default requires a number, string, or boolean",
                )
            default_position = None
            default_parameter_name = ""
            local_names = execution_map.local_names
            continue
        if instruction.kind == "assign":
            assign_value(instruction, logic_value(instruction) if instruction.logic else expression_value(
                instruction.value, instruction.name if instruction.shared else "",
                instruction.name if instruction.local else "",
            ))
        elif instruction.kind == "value_builtin":
            result = builtin_value(
                instruction.value, instruction.arguments, instruction.name if instruction.shared else "",
                instruction.name if instruction.local else "",
            )
            if instruction.name:
                assign_value(instruction, result)
        elif instruction.kind == "eat":
            hint = "No input value was assigned."
            if input_stream is None:
                message = "program input stream is required for eat"
                raise RuntimeError_(message, diagnostic=Diagnostic(*execution_map.positions[current], message, hint))
            try:
                line = "" if input_ended else input_stream.readline()
            except (OSError, UnicodeError) as error:
                message = f"input failed: {error}"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message, hint,
                )) from error
            if line == "":
                input_ended = True
                label = "done"
            else:
                assign_value(instruction, line.removesuffix("\n").removesuffix("\r"))
                label = "input"
            current = next(edge.target for edge in edges if edge.label == label)
            continue
        elif instruction.kind in ("while", "if"):
            if instruction.logic:
                condition = logic_value(instruction)
            elif instruction.value in ("true", "false"):
                condition = instruction.value == "true"
            elif instruction.arguments:
                predicate = logical_predicate_parts(instruction.value)
                value = builtin_value(
                    predicate[0] if predicate else instruction.value.partition("(")[0],
                    instruction.arguments,
                )
                condition = boolean_value(value, "condition requires a boolean value")
                if instruction.value.lstrip(" ").startswith("!"):
                    condition = not condition
            else:
                comparison = (
                    comparison_parts(instruction.value)
                    if program.experimental_functions
                    else COMPARISON.fullmatch(instruction.value)
                )
                if comparison is None:
                    condition = boolean_value(expression_value(instruction.value), "condition requires a boolean value")
                elif program.experimental_functions:
                    condition = comparison_chain_value(comparison)
                else:
                    condition = comparison_value(comparison)
            current = condition_target(instruction.kind, condition, current)
            continue
        elif instruction.kind in ("chirp", "chirp_string"):
            try:
                if instruction.kind == "chirp":
                    value = logic_value(instruction) if instruction.logic else expression_value(instruction.value)
                else:
                    value = instruction.value
                print(format_runtime_value(value), file=output, flush=True)
            except (OSError, UnicodeError) as error:
                if __name__ == "__main__" and output is sys.stdout:
                    sys.stdout = io.StringIO()
                raise RuntimeError_(
                    f"output failed; some output may already have been written: {error}"
                ) from error
        current = edges[0].target


def report_warnings(
    warnings: tuple[Diagnostic, ...], filename: Path, source_lines: list[str],
    *, source_context: bool, output: TextIO,
) -> bool:
    diagnostics = (
        warning.render(filename, source_lines, source_context=source_context)
        for warning in warnings
    )
    return report_diagnostics(diagnostics, filename, output=output, kind="warning")


def report_diagnostics(
    diagnostics: Iterable[str], filename: Path, *, output: TextIO, kind: str,
) -> bool:
    for diagnostic in diagnostics:
        try:
            print(diagnostic, file=output, flush=True)
        except (OSError, UnicodeError) as error:
            report_error(
                f"{safe_display(str(filename))}: {kind} output failed; "
                f"some diagnostics may already have been written: "
                f"{safe_display(str(error))}",
                output,
            )
            return False
    return True


def report_error(message: str, output: TextIO) -> bool:
    try:
        print(message, file=output, flush=True)
    except (OSError, UnicodeError):
        if __name__ == "__main__" and output is sys.stderr:
            sys.stderr = io.StringIO()
        return False
    return True


def render_map(program: Program, output: TextIO) -> None:
    print("Source:", file=output)
    for number, line in enumerate(program.source_lines, 1):
        print(f"{number:4} | {line}", file=output)
    print("Execution boxes (source code-point columns):", file=output)
    render_execution_map(program, program.execution_map, output)
    for function in program.functions:
        print(f"Function {safe_display(function.name)} (source code-point columns):", file=output)
        render_execution_map(program, function.execution_map, output)


def render_execution_map(program: Program, execution_map: ExecutionMap, output: TextIO) -> None:
    visible_nodes = [
        index for index, instruction in enumerate(execution_map.instructions)
        if instruction.kind != "label"
    ]
    display_ids = {
        node_index: display_index
        for display_index, node_index in enumerate(visible_nodes, 1)
    }
    incoming: list[list[int]] = [[] for _ in execution_map.instructions]
    for source in visible_nodes:
        edges = execution_map.outgoing[source]
        for edge in edges:
            if edge.target in display_ids:
                incoming[edge.target].append(source)

    for display_index, node_index in enumerate(visible_nodes, 1):
        instruction = execution_map.instructions[node_index]
        row, column = execution_map.positions[node_index]
        line = program.source_lines[row - 1]
        box_source = line[column - 1:execution_map.end_columns[node_index]]
        sources = ", ".join(
            f"#{display_ids[source]}" for source in incoming[node_index]
        ) or ("(entry)" if instruction.kind in ("start", "function_start") else "(none)")
        output.write(
            f"  #{display_index} {box_source} ({row}:{column}) "
            f"from: {sources} |"
        )
        edges = execution_map.outgoing[node_index]
        if instruction.kind in BRANCH_LABELS:
            branch_edges = {edge.label: edge.target for edge in edges}
            paths = [
                f"{label}: #{display_ids[branch_edges[label]]}"
                for label in BRANCH_LABELS[instruction.kind] if label in branch_edges
            ]
            output.write(f" next: {', '.join(paths)}" if paths else " next: (exit)")
        elif edges:
            output.write(f" next: #{display_ids[edges[0].target]}")
        else:
            output.write(" next: (exit)")
        if any(
            warning.row == row and warning.offset == column
            for warning in execution_map.warnings
        ):
            output.write(" [unreachable]")
        output.write("\n")
    output.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DrunkSpider prototype: first slice")
    parser.add_argument("--version", action="store_true", help="show release and experimental Unicode versions")
    arguments = list(argv) if argv is not None else list(sys.argv[1:])
    parser.add_argument("command", choices=["run", "check", "map"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--spidercam", action="count", default=0, help="show live box states on stderr")
    parser.add_argument(
        "--spidercam-step", action="count", default=0,
        help="show box states and wait for Enter before each box (q to stop)",
    )
    parser.add_argument(
        "--strict-unreachable", action="count", default=0,
        help="fail if any box is unreachable",
    )
    parser.add_argument(
        "--no-source-context", action="count", default=0,
        help="omit source lines and markers from diagnostics",
    )
    parser.add_argument(
        "--coordinate-mode", action="append", choices=("legacy", "display"), default=[],
        help=(
            "map coordinates: legacy (default) or experimental Unicode 18.0.0 display "
            "cells; limited grapheme support, unsupported clusters are errors"
        ),
    )
    parser.add_argument(
        "--experimental-functions", action="count", default=0,
        help="enable experimental same-file synchronous numeric functions and text input (Python only)",
    )
    parser.add_argument(
        "--input-file", action="append", type=Path, default=[],
        help="read experimental eat input from a UTF-8 file instead of standard input (run only)",
    )
    if arguments == ["--version"]:
        print("DrunkSpider 0.1-preview")
        print("display Unicode 18.0.0 (experimental)")
        return 0
    option_arguments = arguments[:arguments.index("--")] if "--" in arguments else arguments
    if "--version" in option_arguments:
        parser.error("--version must be specified alone")
    help_requested = False
    for argument in arguments:
        if argument == "--":
            break
        option = argument.partition("=")[0]
        if argument == "-h" or (
            option.startswith("--") and len(option) > 2 and "--help".startswith(option)
        ):
            help_requested = True
            break
    if help_requested:
        parser.print_help()
        return 0
    args = parser.parse_args(arguments)
    if args.spidercam > 1:
        parser.error("--spidercam may only be specified once")
    if args.spidercam_step > 1:
        parser.error("--spidercam-step may only be specified once")
    if args.strict_unreachable > 1:
        parser.error("--strict-unreachable may only be specified once")
    if args.no_source_context > 1:
        parser.error("--no-source-context may only be specified once")
    if len(args.coordinate_mode) > 1:
        parser.error("--coordinate-mode may only be specified once")
    if args.experimental_functions > 1:
        parser.error("--experimental-functions may only be specified once")
    if len(args.input_file) > 1:
        parser.error("--input-file may only be specified once")
    if args.input_file and args.command != "run":
        parser.error("--input-file is only available with run")
    if args.input_file and not args.experimental_functions:
        parser.error("--input-file requires --experimental-functions")
    if args.command != "run" and (args.spidercam or args.spidercam_step):
        parser.error("--spidercam and --spidercam-step are only available with run")
    try:
        data = args.source.read_bytes()
        try:
            source = data.decode("utf-8").removeprefix("\ufeff")
        except UnicodeDecodeError as error:
            prefix = data[:error.start]
            line = prefix.count(b"\n") + 1
            column = error.start - prefix.rfind(b"\n")
            invalid = data[error.start]
            raise CompileError(
                f"invalid UTF-8 at byte {error.start + 1} "
                f"(line {line}, byte-column {column}, 0x{invalid:02X})"
            ) from error
        coordinate_mode = args.coordinate_mode[0] if args.coordinate_mode else "legacy"
        program = compile_source(
            source, coordinate_mode=coordinate_mode,
            experimental_functions=bool(args.experimental_functions),
        )
        if program.uses_input and args.spidercam_step and not args.input_file:
            parser.error("program input with --spidercam-step requires --input-file to separate control input")
        if not report_warnings(
            program.warnings, args.source, list(program.source_lines),
            source_context=not args.no_source_context, output=sys.stderr,
        ):
            return 1
        if args.strict_unreachable and program.warnings:
            message = (
                "--strict-unreachable rejects unreachable boxes"
                if args.command != "run" else "--strict-unreachable prevents execution"
            )
            if not report_error(
                f"{safe_display(str(args.source))}: error: {safe_display(message)}",
                sys.stderr,
            ):
                return 1
            return 2
        if args.command == "check":
            return 0
        if args.command == "map":
            try:
                render_map(program, sys.stdout)
            except (OSError, UnicodeError) as error:
                report_error(
                    f"{safe_display(str(args.source))}: map output failed; "
                    f"some output may already have been written: {safe_display(str(error))}",
                    sys.stderr,
                )
                return 1
            return 0
        with ExitStack() as stack:
            input_stream = (
                stack.enter_context(args.input_file[0].open("r", encoding="utf-8", newline=None))
                if args.input_file else sys.stdin
            )
            execute(
                program, sys.stdout,
                observation=sys.stderr if args.spidercam or args.spidercam_step else None,
                step_input=sys.stdin if args.spidercam_step else None,
                input_stream=input_stream,
            )
    except CompileError as error:
        source_lines = source.replace("\r\n", "\n").split("\n") if error.diagnostics or error.warnings else []
        if not report_warnings(
            error.warnings, args.source, source_lines,
            source_context=not args.no_source_context, output=sys.stderr,
        ):
            return 1
        if error.diagnostics:
            diagnostics = (
                diagnostic.render(
                    args.source, source_lines,
                    source_context=not args.no_source_context,
                )
                for diagnostic in error.diagnostics
            )
            if not report_diagnostics(
                diagnostics, args.source, output=sys.stderr, kind="diagnostic",
            ):
                return 1
        else:
            if not report_error(
                f"{safe_display(str(args.source))}: {safe_display(str(error))}",
                sys.stderr,
            ):
                return 1
        return 2
    except OSError as error:
        message = str(error)
        error_filename = (
            os.fsdecode(error.filename)
            if error.filename is not None
            else str(args.source)
        )
        if any(0xDC80 <= ord(char) <= 0xDCFF for char in error_filename):
            message = error.strerror or message
        if not report_error(
            f"{safe_display(error_filename)}: {safe_display(message)}",
            sys.stderr,
        ):
            return 1
        return 2
    except RuntimeError_ as error:
        if error.diagnostic is not None:
            rendered = error.diagnostic.render(
                args.source, list(program.source_lines),
                source_context=not args.no_source_context,
            )
        else:
            rendered = f"{safe_display(str(args.source))}: {safe_display(str(error))}"
        if error.diagnostic is not None:
            if not report_diagnostics(
                (rendered,), args.source, output=sys.stderr, kind="diagnostic",
            ):
                return 1
        elif not report_error(rendered, sys.stderr):
            return 1
        return 1
    except ExecutionInterrupted as error:
        if not report_error(
            f"{safe_display(str(args.source))}: {safe_display(str(error))}",
            sys.stderr,
        ):
            return 1
        return 130
    except KeyboardInterrupt:
        if not report_error(f"{safe_display(str(args.source))}: interrupted by user", sys.stderr):
            return 1
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
