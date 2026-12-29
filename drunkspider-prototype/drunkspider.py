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
def _box_error_source_offset(line: str, start: int) -> int | None:
    depth = 1
    quoted = False
    escaped = False
    quote_start = None
    nested_start = None
    for index, character in enumerate(line[start + 1:], start + 1):
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
                quote_start = None
        elif character == '"':
            quoted = True
            quote_start = index
        elif character == "[":
            if nested_start is None:
                nested_start = index
            depth += 1
        elif character == "]":
            depth -= 1
            if depth == 0:
                return nested_start
    return quote_start if quoted else None


def scan_box(line: str, start: int) -> tuple[str, int] | None:
    if start >= len(line) or line[start] != "[":
        return None
    depth = 1
    quoted = False
    escaped = False
    for index in range(start + 1, len(line)):
        character = line[index]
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
                return line[start + 1:index], index + 1
    return None


EXPRESSION = rf"{VALUE}(?: *\+ *{VALUE})?"
ASSIGN = re.compile(rf"(?:(?:🕸|web) +)?({IDENTIFIER}) *= *({EXPRESSION})")
COMPARISON = re.compile(rf"({VALUE}) *(<=|>=|==|!=|<|>) *({VALUE})")
CONDITIONAL = re.compile(r"(while|else if|if) *\( *(.*?) *\)")
EACH_HEADER = re.compile(rf"each +({IDENTIFIER}) +in +(.+)")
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
INDEX_ASSIGN = re.compile(rf"({IDENTIFIER}(?:\[[^\[\]]+\])+)\s*=\s*(.+)")
RETURN = re.compile(r"return(?: +(.+))?")
EAT = re.compile(rf"eat +(🪰|fly) +as +(web +)?({IDENTIFIER})")
VALUE_BUILTIN_ARITY = {
    "toNumber": 1, "canConvertToNumber": 1, "toString": 1, "trim": 1, "length": 1,
    "normalizeNFC": 1, "split": 2, "join": 2, "copyList": 1, "removeAt": 2, "pop": 1, "shift": 1,
    "find": 2, "findLast": 2, "contains": 2,
    "toUpper": 1, "toLower": 1,
    "containsText": 2, "startsWith": 2, "endsWith": 2,
    "findText": 2, "findTextLast": 2,
    "substring": 3, "replace": 3,
}
VALUE_BUILTINS = frozenset(VALUE_BUILTIN_ARITY)
PREDICATE_BUILTINS = frozenset({
    "canConvertToNumber", "contains", "containsText", "startsWith", "endsWith",
})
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
BRANCH_LABELS = {
    "if": ("true", "false"), "while": ("true", "false"),
    "for": ("true", "false"), "each": ("true", "false"),
    "eat": ("input", "done"),
}
RuntimeValue = int | str | bool | list["RuntimeValue"]
FUNCTION_RESERVED_NAMES = frozenset({
    "start", "end", "chirp", "while", "for", "each", "break", "continue", "if", "else", "web", "function", "return", "weave", "publish",
    "true", "false", "local", "eat", "input", "done", "coffee", "cf", "home", "fly",
    "push", "unshift", "insert", "removeValue", "reverse", "clear", "sort", "sortDescending",
}) | VALUE_BUILTINS
ALIAS_RESERVED_NAMES = frozenset({"coffee", "cf", "web", "home", "fly"})
RESERVED_VARIABLE_NAMES = ALIAS_RESERVED_NAMES | frozenset({"break", "continue"})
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
        box_offset: int | None = None,
    ):
        self.warnings = warnings
        self.diagnostics = () if isinstance(message, str) else message
        self.box_offset = box_offset
        super().__init__(
            message if isinstance(message, str)
            else "\n".join(str(diagnostic) for diagnostic in message)
        )


class StringLiteralError(CompileError):
    def __init__(self, message: str, offset: int):
        self.offset = offset
        super().__init__(message)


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
class FunctionArgumentFrame:
    kind: str
    expressions: tuple[str, ...]
    index: int = 0
    value: RuntimeValue | None = None
    values: tuple[RuntimeValue, ...] = ()
    name: str = ""
    negated: bool = False


@dataclass(frozen=True)
class FunctionCallContinuation:
    name: str
    arguments: tuple[str, ...]
    argument_index: int
    argument_values: tuple[RuntimeValue, ...]
    argument_frames: tuple[FunctionArgumentFrame, ...]


@dataclass(frozen=True)
class FunctionComparisonOperand:
    function_name: str = ""
    arguments: tuple[str, ...] = ()
    expression: str = ""
    function_expression: bool = False


@dataclass(frozen=True)
class FunctionComparisonChain:
    operands: tuple[FunctionComparisonOperand, ...]
    operators: tuple[str, ...]
    negated: bool = False


@dataclass(frozen=True)
class Instruction:
    kind: str
    value: str = ""
    name: str = ""
    arguments: tuple[str, ...] = ()
    shared: bool = False
    local: bool = False
    logic: tuple[tuple[str, int | None], ...] = ()
    logic_negated: bool = False
    function_logic_index: int | None = None
    function_logic_result: RuntimeValue = False
    function_call: bool = False
    function_negated: bool = False
    function_comparison_operator: str = ""
    function_comparison_operand: str = ""
    function_comparison_on_left: bool = False
    function_comparison_value: RuntimeValue | None = None
    function_comparison_second_name: str = ""
    function_comparison_second_arguments: tuple[str, ...] = ()
    function_comparison_second_call: bool = False
    function_comparison_negated: bool = False
    function_comparison_chain: FunctionComparisonChain | None = None
    function_comparison_chain_index: int = 0
    function_comparison_chain_previous: RuntimeValue | None = None
    function_expression: bool = False
    pending_function_calls: tuple[FunctionCallContinuation, ...] = ()
    default_parameter_index: int | None = None
    for_initial: str = ""
    for_update: str = ""
    for_initial_logic: tuple[tuple[str, int | None], ...] = ()
    for_initial_logic_negated: bool = False
    for_initial_comparison_chain: FunctionComparisonChain | None = None
    for_update_logic: tuple[tuple[str, int | None], ...] = ()
    for_update_logic_negated: bool = False
    for_update_comparison_chain: FunctionComparisonChain | None = None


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


def format_runtime_value(value: RuntimeValue, active_lists: set[int] | None = None) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        active_lists = set() if active_lists is None else active_lists
        identity = id(value)
        if identity in active_lists:
            return "<cycle>"
        active_lists.add(identity)
        try:
            items = (
                '"' + item.replace("\\", "\\\\").replace('"', '\\"')
                .replace("\n", "\\n").replace("\t", "\\t") + '"'
                if isinstance(item, str) else format_runtime_value(item, active_lists)
                for item in value
            )
            return "[" + ", ".join(items) + "]"
        finally:
            active_lists.remove(identity)
    return value if isinstance(value, str) else format(Decimal(value), "f")


def to_string_value(value: RuntimeValue) -> str:
    text = format_runtime_value(value)
    return text if len(text) <= TO_STRING_LIMIT else text[:TO_STRING_LIMIT - 1] + "…"


def runtime_values_equal(
    left: RuntimeValue, right: RuntimeValue, visited: set[tuple[int, int]] | None = None,
) -> bool:
    if type(left) is not type(right):
        return False
    if not isinstance(left, list):
        return left == right
    if left is right:
        return True
    if visited is None:
        visited = set()
    pair = (id(left), id(right))
    if pair in visited:
        return True
    visited.add(pair)
    return len(left) == len(right) and all(
        runtime_values_equal(left_item, right_item, visited)
        for left_item, right_item in zip(left, right)
    )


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
        escape_offset = position
        position += 1
        escaped = literal[position]
        if escaped in escapes:
            result.append(escapes[escaped])
            position += 1
        elif escaped == "u":
            match = re.match(r"u\{([0-9a-fA-F]{1,6})\}", literal[position:])
            if match is None:
                raise StringLiteralError("invalid Unicode escape", escape_offset)
            value = int(match.group(1), 16)
            if value > 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                raise StringLiteralError("Unicode escape is not a scalar value", escape_offset)
            result.append(chr(value))
            position += len(match.group(0))
        else:
            raise StringLiteralError(f"unsupported escape: \\{escaped}", escape_offset)
    return "".join(result)


def validate_function_expression(expression: str, line_number: int) -> None:
    for operand in value_expression_leaf_operands(expression):
        if re.fullmatch(STRING_LITERAL, operand):
            parse_string(operand)
        elif (list_items := list_literal_parts(operand)) is not None:
            for item in list_items:
                validate_function_argument_expression(item, line_number)
        elif sliced := slice_expression_parts(operand):
            validate_function_argument_expression(sliced[0], line_number)
            for endpoint in sliced[1:]:
                if endpoint is not None:
                    validate_function_argument_expression(endpoint, line_number)
        elif indexed := index_expression_parts(operand):
            validate_function_expression(indexed[0], line_number)
            validate_function_expression(indexed[1], line_number)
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
                    function_call = function_call_expression_parts(operand, line_number)
                    function_chain = function_comparison_chain_parts(operand, line_number)
                    if function_call is None and function_chain is None:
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
                and (
                    FUNCTION_CALL.fullmatch(unwrap_outer_parentheses(operand))
                    or contains_function_call_in_argument(operand, 0)
                )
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


def bracket_access_parts(expression: str) -> tuple[str, str] | None:
    expression = expression.strip(" ")
    if not expression.endswith("]"):
        return None
    brackets: list[int] = []
    quoted = False
    escaped = False
    matching_open = None
    for position, character in enumerate(expression):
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
            brackets.append(position)
        elif character == "]":
            if not brackets:
                return None
            opening = brackets.pop()
            if position == len(expression) - 1:
                matching_open = opening
    if quoted or brackets or matching_open is None:
        return None
    base = expression[:matching_open].strip(" ")
    contents = expression[matching_open + 1:-1].strip(" ")
    return (base, contents) if base else None


def slice_endpoint_parts(contents: str) -> tuple[str, str] | None:
    parentheses = 0
    brackets = 0
    quoted = False
    escaped = False
    separator = None
    for position, character in enumerate(contents):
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
            parentheses += 1
        elif character == ")":
            parentheses -= 1
        elif character == "[":
            brackets += 1
        elif character == "]":
            brackets -= 1
        elif character == ":" and parentheses == 0 and brackets == 0:
            if separator is not None:
                return None
            separator = position
    if separator is None:
        return None
    return (
        contents[:separator].strip(" "),
        contents[separator + 1:].strip(" "),
    )


def slice_expression_parts(
    expression: str,
) -> tuple[str, str | None, str | None] | None:
    access = bracket_access_parts(expression)
    if access is None:
        return None
    endpoints = slice_endpoint_parts(access[1])
    if endpoints is None:
        return None
    return access[0], endpoints[0] or None, endpoints[1] or None


def index_expression_parts(expression: str) -> tuple[str, str] | None:
    access = bracket_access_parts(expression)
    if access is None or not access[1] or slice_endpoint_parts(access[1]) is not None:
        return None
    return access


def list_literal_parts(expression: str) -> tuple[str, ...] | None:
    expression = expression.strip(" ")
    if not expression.startswith("["):
        return None
    bracket_depth = 0
    quoted = False
    escaped = False
    for position, character in enumerate(expression):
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
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
            if bracket_depth == 0:
                if position != len(expression) - 1:
                    return None
                contents = expression[1:position].strip(" ")
                return split_builtin_arguments(contents)
            if bracket_depth < 0:
                return None
    return None


def value_expression_parts(expression: str) -> tuple[str, ...] | None:
    unwrapped = unwrap_outer_parentheses(expression)
    if unwrapped != expression and _has_top_level_addition(unwrapped):
        expression = unwrapped

    operands: list[str] = []
    start = 0
    depth = 0
    bracket_depth = 0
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
        elif character == "[":
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
            if bracket_depth < 0:
                return None
        elif character == "+" and depth == 0 and bracket_depth == 0:
            operand = expression[start:position].strip(" ")
            if not _is_value_expression_operand(operand):
                return None
            operands.append(operand)
            start = position + 1
        position += 1
    final_operand = expression[start:].strip(" ")
    if depth or bracket_depth or quoted or not _is_value_expression_operand(final_operand):
        return None
    operands.append(final_operand)
    return tuple(operands)


def _is_value_expression_operand(operand: str) -> bool:
    if (
        re.fullmatch(SCALAR_VALUE, operand)
        or value_builtin_call_parts(operand) is not None
        or list_literal_parts(operand) is not None
    ):
        return True
    if sliced := slice_expression_parts(operand):
        return (
            _is_value_expression_operand(sliced[0])
            and all(
                endpoint is None or _is_value_expression_operand(endpoint)
                for endpoint in sliced[1:]
            )
        )
    if indexed := index_expression_parts(operand):
        return all(_is_value_expression_operand(part) for part in indexed)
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
    bracket_depth = 0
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
        elif character == "[":
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
        elif character == "+" and depth == 0 and bracket_depth == 0:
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


def default_expression_leaf_operands(expression: str, line_number: int) -> tuple[str, ...]:
    leaves: list[str] = []
    pending = [expression]
    while pending:
        current = unwrap_outer_parentheses(pending.pop())
        call = function_call_expression_parts(current, line_number)
        if call is not None:
            pending.extend(reversed(call[1]))
            continue
        if (list_items := list_literal_parts(current)) is not None:
            pending.extend(reversed(list_items))
            continue
        if sliced := slice_expression_parts(current):
            pending.extend(reversed(tuple(part for part in sliced if part is not None)))
            continue
        terms = function_argument_addition_parts(current)
        if terms is not None:
            pending.extend(reversed(terms))
            continue
        builtin = value_builtin_call_parts(current)
        if builtin is not None:
            pending.extend(reversed(split_builtin_arguments(builtin[1])))
            continue
        leaves.append(current)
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
            elif (list_items := list_literal_parts(operand)) is not None:
                for item in list_items:
                    validate_builtin_argument(item, line_number)
            elif sliced := slice_expression_parts(operand):
                for part in sliced:
                    if part is not None:
                        validate_builtin_argument(part, line_number)
            elif operand.startswith('"'):
                parse_string(operand)
            else:
                parse_value(operand)


def function_comparison_chain_parts(
    expression: str, line_number: int,
) -> FunctionComparisonChain | None:
    negated = False
    negation = re.match(r"! *\(", expression)
    if negation is not None:
        group = parenthesized_parts(expression, negation.end() - 1)
        if group is not None and not expression[group[1]:].strip(" "):
            expression = group[0].strip(" ")
            negated = True
    comparison = comparison_parts(
        unwrap_outer_parentheses(expression),
        allow_function_calls=True,
    )
    if comparison is None:
        return None
    operands, operators = comparison
    parsed_operands: list[FunctionComparisonOperand] = []
    has_function_call = False
    for operand in operands:
        function_call = function_call_expression_parts(operand, line_number)
        if function_call is not None:
            has_function_call = True
            name, arguments, _ = function_call
            parsed_operands.append(FunctionComparisonOperand(name, arguments))
            continue
        if contains_function_call_in_argument(operand, line_number):
            validate_function_argument_expression(operand, line_number)
            has_function_call = True
            parsed_operands.append(FunctionComparisonOperand(
                expression=operand, function_expression=True,
            ))
        else:
            validate_expression(operand, line_number)
            parsed_operands.append(FunctionComparisonOperand(expression=operand))
    if not has_function_call:
        return None
    return FunctionComparisonChain(tuple(parsed_operands), tuple(operators), negated)


def function_comparison_parts(
    expression: str, line_number: int,
) -> tuple[
    str, tuple[str, ...], str, str, bool, bool, tuple[str, tuple[str, ...]] | None,
] | None:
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
    if len(operators) != 1:
        return None
    if len(function_calls) == 2:
        if [index for index, _ in function_calls] != [0, 1]:
            raise CompileError(
                f"line {line_number}: function calls must be direct comparison operands"
            )
        parsed_calls: list[tuple[str, tuple[str, ...]]] = []
        for _, function_call in function_calls:
            name, arguments_text = function_call.groups()
            arguments = tuple(
                unwrap_outer_parentheses(argument)
                for argument in split_builtin_arguments(arguments_text)
            )
            for argument in arguments:
                validate_function_argument_expression(argument, line_number)
            parsed_calls.append((name, arguments))
        return (
            parsed_calls[0][0],
            parsed_calls[0][1],
            operators[0],
            "",
            True,
            negated,
            parsed_calls[1],
        )
    function_index, function_call = function_calls[0]
    name, arguments_text = function_call.groups()
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(arguments_text)
    )
    for argument in arguments:
        validate_function_argument_expression(argument, line_number)
    other_operand = operands[1 - function_index]
    validate_expression(other_operand, line_number)
    return name, arguments, operators[0], other_operand, function_index == 0, negated, None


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
    bracket_depth = 0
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
        elif character == "[":
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
        elif character == "," and depth == 0 and bracket_depth == 0:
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
    opening = re.match(r"(while|else if|if) *\(", content)
    if opening is None:
        return None
    condition = parenthesized_parts(content, opening.end() - 1)
    if condition is None or content[condition[1]:].strip(" "):
        return None
    kind = "if" if opening.group(1) == "else if" else opening.group(1)
    return kind, condition[0].strip(" ")


def for_header_parts(content: str) -> tuple[str, str, str] | None:
    opening = re.match(r"for *\(", content)
    if opening is None:
        return None
    header = parenthesized_parts(content, opening.end() - 1)
    if header is None or content[header[1]:].strip(" "):
        return None
    parts: list[str] = []
    start = depth = bracket_depth = 0
    quoted = escaped = False
    for position, character in enumerate(header[0]):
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
        elif character == "[":
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
        elif character == ";" and depth == 0 and bracket_depth == 0:
            parts.append(header[0][start:position].strip(" "))
            start = position + 1
    parts.append(header[0][start:].strip(" "))
    if len(parts) != 3 or not all(parts):
        return None
    return parts[0], parts[1], parts[2]


def parse_builtin_arguments(name: str, text: str, line_number: int) -> tuple[str, ...]:
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(text)
    )
    if len(arguments) != VALUE_BUILTIN_ARITY[name]:
        raise CompileError(f"line {line_number}: {builtin_arity_message(name)}")
    for argument in arguments:
        validate_builtin_argument(argument, line_number)
    return arguments


def validate_builtin_argument(argument: str, line_number: int) -> None:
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
    elif contains_function_call_in_argument(argument, line_number):
        validate_function_argument_expression(argument, line_number)
    elif value_expression_parts(argument) is not None:
        validate_expression(argument, line_number)
    else:
        raise CompileError(f"line {line_number}: unsupported or invalid builtin argument")


def parse_function_builtin_arguments(
    name: str, text: str, line_number: int,
) -> tuple[str, ...]:
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(text)
    )
    if len(arguments) != VALUE_BUILTIN_ARITY[name]:
        raise CompileError(f"line {line_number}: {builtin_arity_message(name)}")
    for argument in arguments:
        if contains_function_call_in_argument(argument, line_number):
            validate_function_argument_expression(argument, line_number)
        else:
            validate_builtin_argument(argument, line_number)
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
    opening = re.match(rf"({IDENTIFIER})\(", call_expression)
    if opening is None:
        return None
    call_parts = parenthesized_parts(call_expression, opening.end() - 1)
    if call_parts is None or call_expression[call_parts[1]:].strip(" "):
        return None
    name = opening.group(1)
    arguments_text = call_parts[0]
    if name in FUNCTION_RESERVED_NAMES:
        return None
    arguments = tuple(
        unwrap_outer_parentheses(argument)
        for argument in split_builtin_arguments(arguments_text)
    )
    for argument in arguments:
        validate_function_argument_expression(argument, line_number)
    return name, arguments, negated


def function_calls_in_expression(
    expression: str, line_number: int,
) -> tuple[tuple[str, tuple[str, ...], bool], ...]:
    calls: list[tuple[str, tuple[str, ...], bool]] = []
    pending = [expression]
    while pending:
        current = unwrap_outer_parentheses(pending.pop())
        call = function_call_expression_parts(current, line_number)
        if call is not None:
            calls.append(call)
            pending.extend(call[1])
            continue
        if (list_items := list_literal_parts(current)) is not None:
            pending.extend(list_items)
            continue
        if sliced := slice_expression_parts(current):
            pending.extend(part for part in sliced if part is not None)
            continue
        if predicate := logical_predicate_parts(current):
            if predicate[2]:
                pending.extend(split_builtin_arguments(predicate[1]))
                continue
        builtin = value_builtin_call_parts(current)
        if builtin is not None:
            pending.extend(parse_function_builtin_arguments(
                builtin[0], builtin[1], line_number,
            ))
            continue
        terms = function_argument_addition_parts(current)
        if terms is not None:
            pending.extend(terms)
    return tuple(calls)


def function_argument_addition_parts(expression: str) -> tuple[str, ...] | None:
    unwrapped = unwrap_outer_parentheses(expression)
    if unwrapped != expression and _has_top_level_addition(unwrapped):
        expression = unwrapped
    terms: list[str] = []
    start = 0
    depth = 0
    bracket_depth = 0
    quoted = False
    escaped = False
    for position, character in enumerate(expression):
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
        elif character == "[":
            bracket_depth += 1
        elif character == "]":
            bracket_depth -= 1
        elif character == "+" and depth == 0 and bracket_depth == 0:
            term = expression[start:position].strip(" ")
            if not term:
                raise CompileError("unsupported or invalid expression")
            terms.append(term)
            start = position + 1
    if not terms:
        return None
    final_term = expression[start:].strip(" ")
    if depth or bracket_depth or quoted or not final_term:
        raise CompileError("unsupported or invalid expression")
    terms.append(final_term)
    return tuple(terms)


def validate_function_argument_expression(expression: str, line_number: int) -> None:
    terms = function_argument_addition_parts(expression)
    if terms is not None:
        for term in terms:
            validate_function_argument_expression(term, line_number)
        return
    call = function_call_expression_parts(expression, line_number)
    if call is not None:
        if call[2]:
            raise CompileError(f"line {line_number}: unsupported or invalid expression")
        return
    if predicate := logical_predicate_parts(expression):
        if predicate[2]:
            for argument in split_builtin_arguments(predicate[1]):
                validate_function_argument_expression(argument, line_number)
            return
    builtin = value_builtin_call_parts(unwrap_outer_parentheses(expression))
    if builtin is not None:
        parse_function_builtin_arguments(builtin[0], builtin[1], line_number)
        return
    if (list_items := list_literal_parts(expression)) is not None:
        for item in list_items:
            validate_function_argument_expression(item, line_number)
        return
    if sliced := slice_expression_parts(expression):
        for part in sliced:
            if part is not None:
                validate_function_argument_expression(part, line_number)
        return
    if contains_function_call_in_argument(expression, line_number):
        raise CompileError(f"line {line_number}: unsupported or invalid expression")
    validate_function_expression(expression, line_number)


def contains_function_call_in_argument(expression: str, line_number: int) -> bool:
    if function_call_expression_parts(expression, line_number) is not None:
        return True
    if predicate := logical_predicate_parts(expression):
        if any(
            contains_function_call_in_argument(argument, line_number)
            for argument in split_builtin_arguments(predicate[1])
        ):
            return True
    terms = function_argument_addition_parts(expression)
    if terms is not None:
        return any(
            contains_function_call_in_argument(term, line_number)
            for term in terms
        )
    if (list_items := list_literal_parts(expression)) is not None:
        return any(
            contains_function_call_in_argument(item, line_number)
            for item in list_items
        )
    if sliced := slice_expression_parts(expression):
        return any(
            contains_function_call_in_argument(part, line_number)
            for part in sliced
            if part is not None
        )
    builtin = value_builtin_call_parts(unwrap_outer_parentheses(expression))
    if builtin is not None:
        return any(
            contains_function_call_in_argument(argument, line_number)
            for argument in split_builtin_arguments(builtin[1])
        )
    return False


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
    if content in ("break", "continue"):
        return Instruction(content)
    if content == "else":
        return Instruction("else")
    if content.startswith("each"):
        if not experimental_functions:
            raise CompileError(f"line {line_number}: each requires --experimental-functions")
        header = EACH_HEADER.fullmatch(content)
        if header is None:
            raise CompileError(f"line {line_number}: expected each item in expression")
        name, expression = header.groups()
        validate_function_argument_expression(expression, line_number)
        return Instruction("each", expression, name=name, function_expression=True)
    if content.startswith("for"):
        parts = for_header_parts(content)
        if parts is None:
            raise CompileError(
                f"line {line_number}: expected for (initialization; condition; update)"
            )
        initialization = parse_instruction(
            parts[0], line_number, experimental_functions=experimental_functions,
            function_map=function_map,
        )
        update = parse_instruction(
            parts[2], line_number, experimental_functions=experimental_functions,
            function_map=function_map,
        )
        if (
            initialization.kind not in ("assign", "value_builtin", "call")
            or update.kind not in ("assign", "value_builtin", "call")
            or initialization.name != update.name
            or initialization.shared or initialization.local
            or update.shared or update.local
            or (
                initialization.function_call
                and initialization.function_comparison_chain is None
                and initialization.kind != "call"
            )
            or (
                initialization.function_expression
                and initialization.kind != "assign"
            )
            or (
                update.function_call
                and update.function_comparison_chain is None
                and update.kind != "call"
            )
            or (
                update.function_expression
                and update.kind != "assign"
            )
        ):
            raise CompileError(
                f"line {line_number}: for initialization and update must be plain assignments "
                "to the same loop variable"
            )
        condition = parse_instruction(
            f"if ({parts[1]})", line_number,
            experimental_functions=experimental_functions,
            function_map=function_map,
        )
        if condition.kind != "if":
            raise CompileError(f"line {line_number}: unsupported for condition")
        initial_expression = (
            initialization.value
            if initialization.kind == "assign"
            else f"{initialization.value}({', '.join(initialization.arguments)})"
        )
        update_expression = (
            update.value
            if update.kind == "assign"
            else f"{update.value}({', '.join(update.arguments)})"
        )
        return replace(
            condition, kind="for", name=initialization.name,
            for_initial=initial_expression, for_update=update_expression,
            for_initial_logic=initialization.logic,
            for_initial_logic_negated=initialization.logic_negated,
            for_initial_comparison_chain=initialization.function_comparison_chain,
            for_update_logic=update.logic,
            for_update_logic_negated=update.logic_negated,
            for_update_comparison_chain=update.function_comparison_chain,
        )
    if experimental_functions:
        if mutator := FUNCTION_CALL.fullmatch(content):
            name, argument_text = mutator.groups()
            arity = {
                "push": 2, "unshift": 2, "insert": 3, "removeValue": 2,
                "reverse": 1, "clear": 1, "sort": 1, "sortDescending": 1,
            }.get(name)
            if arity is not None:
                arguments = split_builtin_arguments(argument_text)
                if len(arguments) != arity:
                    raise CompileError(
                        f"line {line_number}: {name} expects exactly {arity} arguments"
                    )
                for argument in arguments:
                    validate_function_argument_expression(argument, line_number)
                return Instruction(name, arguments=arguments)
        assigned_builtin = VALUE_CALL_ASSIGN.fullmatch(content)
        builtin_call_match = VALUE_CALL.fullmatch(content)
        builtin_call = None
        if builtin_call_match is None:
            candidate_call = value_builtin_call_parts(content)
            if candidate_call is not None and any(
                (
                    (parts := value_expression_parts(argument)) is not None and len(parts) > 1
                ) or index_expression_parts(argument) is not None
                for argument in split_builtin_arguments(candidate_call[1])
            ) or (
                candidate_call is not None
                and contains_function_call_in_argument(content, line_number)
            ):
                builtin_call = candidate_call
        if assigned_builtin is not None or builtin_call is not None:
            if assigned_builtin is not None:
                destination, name, expression = assigned_builtin.groups()
                nested_expression = f"{name}({expression})"
                if contains_function_call_in_argument(nested_expression, line_number):
                    validate_function_argument_expression(nested_expression, line_number)
                    return Instruction(
                        "assign", nested_expression, destination,
                        shared=content.startswith(("web ", "🕸 ")),
                        local=content.startswith("local "),
                        function_expression=True,
                    )
            else:
                assert builtin_call is not None
                name, expression = builtin_call
                destination = ""
                nested_expression = f"{name}({expression})"
                if contains_function_call_in_argument(nested_expression, line_number):
                    validate_function_argument_expression(nested_expression, line_number)
                    return Instruction(
                        "evaluate", nested_expression, function_expression=True,
                    )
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
                if function_chain := function_comparison_chain_parts(expression, line_number):
                    first_call = next(
                        (operand for operand in function_chain.operands if operand.function_name),
                        None,
                    )
                    return Instruction(
                        "return_comparison",
                        first_call.function_name if first_call is not None else "",
                        arguments=first_call.arguments if first_call is not None else (),
                        function_call=first_call is not None,
                        function_comparison_chain=function_chain,
                    )
                if function_comparison := function_comparison_parts(expression, line_number):
                    (
                        name, arguments, operator, operand, on_left, negated,
                        second_call,
                    ) = function_comparison
                    return Instruction(
                        "return_comparison", name, arguments=arguments,
                        function_comparison_operator=operator,
                        function_comparison_operand=operand,
                        function_comparison_on_left=on_left,
                        function_comparison_second_name=second_call[0] if second_call else "",
                        function_comparison_second_arguments=second_call[1] if second_call else (),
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
                        (
                            name, arguments, operator, operand, on_left, negated,
                            second_call,
                        ) = function_comparison
                        return Instruction(
                            "return_comparison", name, arguments=arguments,
                            function_comparison_operator=operator,
                            function_comparison_operand=operand,
                            function_comparison_on_left=on_left,
                            function_comparison_second_name=second_call[0] if second_call else "",
                            function_comparison_second_arguments=second_call[1] if second_call else (),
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
                logical_expression = logical_expression_parts(expression)
                logic_negated = False
                if logical_expression is None:
                    logical_expression = logical_expression_not_parts(expression)
                    logic_negated = logical_expression is not None
                if logical_expression is not None:
                    return Instruction(
                        "return", expression,
                        logic=compile_logic(logical_expression, line_number),
                        logic_negated=logic_negated,
                    )
                if contains_function_call_in_argument(expression, line_number):
                    validate_function_argument_expression(expression, line_number)
                    return Instruction(
                        "return", expression, function_expression=True,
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
                elif contains_function_call_in_argument(expression, line_number):
                    validate_function_argument_expression(expression, line_number)
                    return Instruction(
                        "return", expression, function_expression=True,
                    )
                else:
                    validate_function_expression(expression, line_number)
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
                    validate_function_argument_expression(argument, line_number)
                return Instruction(
                    "call", name, destination, arguments,
                    content.startswith(("web ", "🕸 ")),
                    content.startswith("local "),
                )
    if experimental_functions and (index_assignment := INDEX_ASSIGN.fullmatch(content)):
        target, expression = index_assignment.groups()
        if index_expression_parts(target) is None:
            raise CompileError(f"line {line_number}: unsupported indexed assignment")
        validate_function_argument_expression(target, line_number)
        validate_function_argument_expression(expression, line_number)
        return Instruction("index_assign", expression, target)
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
            if function_chain := function_comparison_chain_parts(expression, line_number):
                first_call = next(
                    (operand for operand in function_chain.operands if operand.function_name),
                    None,
                )
                return Instruction(
                    "assign", first_call.function_name if first_call is not None else "",
                    assignment.group(1),
                    arguments=first_call.arguments if first_call is not None else (),
                    shared=content.startswith(("web ", "🕸 ")),
                    local=content.startswith("local "),
                    function_call=first_call is not None,
                    function_comparison_chain=function_chain,
                )
            function_comparison = function_comparison_parts(expression, line_number)
            if function_comparison is not None:
                (
                    name, arguments, operator, operand, on_left, negated,
                    second_call,
                ) = function_comparison
                return Instruction(
                    "assign", name, assignment.group(1), arguments=arguments,
                    shared=content.startswith(("web ", "🕸 ")),
                    local=content.startswith("local "),
                    function_call=True,
                    function_comparison_operator=operator,
                    function_comparison_operand=operand,
                    function_comparison_on_left=on_left,
                    function_comparison_second_name=second_call[0] if second_call else "",
                    function_comparison_second_arguments=second_call[1] if second_call else (),
                    function_comparison_negated=negated,
                )
            if contains_function_call_in_argument(expression, line_number):
                validate_function_argument_expression(expression, line_number)
                return Instruction(
                    "assign", expression, assignment.group(1),
                    shared=content.startswith(("web ", "🕸 ")),
                    local=experimental_functions and content.startswith("local "),
                    function_expression=True,
                )
        logical_expression = logical_expression_parts(expression)
        logic_negated = False
        if logical_expression is None:
            logical_expression = logical_expression_not_parts(expression)
            logic_negated = logical_expression is not None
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
            logic_negated=logic_negated,
        )
    if experimental_functions:
        branch = conditional_parts(content)
    else:
        conditional = CONDITIONAL.fullmatch(content)
        branch = conditional.groups() if conditional else None
    if branch is not None:
        kind, condition = branch
        if kind == "else if":
            kind = "if"
        if experimental_functions:
            if logical_expression := logical_expression_parts(condition):
                return Instruction(kind, condition, logic=compile_logic(logical_expression, line_number))
            if logical_comparison_not_parts(condition):
                validate_expression(condition, line_number)
                return Instruction(kind, condition)
            if logical_expression_not_parts(condition):
                logical_expression = logical_expression_not_parts(condition)
                assert logical_expression is not None
                return Instruction(
                    kind, condition,
                    logic=compile_logic(logical_expression, line_number),
                    logic_negated=True,
                )
            if LOGICAL_NOT.fullmatch(condition):
                validate_expression(condition, line_number)
                return Instruction(kind, condition)
            if predicate := logical_predicate_parts(condition):
                name, arguments_text, _ = predicate
                if contains_function_call_in_argument(condition, line_number):
                    validate_function_argument_expression(condition, line_number)
                    return Instruction(
                        kind, condition, function_expression=True,
                    )
                arguments = parse_builtin_arguments(name, arguments_text, line_number)
                return Instruction(kind, condition, arguments=arguments)
            function_call = function_call_expression_parts(condition, line_number)
            if function_call is not None:
                name, arguments, negated = function_call
                return Instruction(
                    kind, name, arguments=arguments, function_call=True,
                    function_negated=negated,
                )
            function_comparison_chain = function_comparison_chain_parts(
                condition, line_number,
            )
            if function_comparison_chain is not None:
                first_call = next(
                    (operand for operand in function_comparison_chain.operands if operand.function_name),
                    None,
                )
                return Instruction(
                    kind,
                    first_call.function_name if first_call is not None else "",
                    arguments=first_call.arguments if first_call is not None else (),
                    function_call=first_call is not None,
                    function_comparison_chain=function_comparison_chain,
                )
            if re.fullmatch(rf"(?:{IDENTIFIER}|web +{IDENTIFIER})", condition):
                return Instruction(kind, condition)
        if condition not in ("true", "false"):
            if experimental_functions:
                function_comparison = function_comparison_parts(condition, line_number)
                if function_comparison is not None:
                    (
                        name, arguments, operator, operand, on_left, negated,
                        second_call,
                    ) = function_comparison
                    return Instruction(
                        kind, name, arguments=arguments, function_call=True,
                        function_comparison_operator=operator,
                        function_comparison_operand=operand,
                        function_comparison_on_left=on_left,
                        function_comparison_second_name=second_call[0] if second_call else "",
                        function_comparison_second_arguments=second_call[1] if second_call else (),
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
        try:
            text = parse_string(output_string.group(1))
        except StringLiteralError as cause:
            raise CompileError(
                str(cause),
                box_offset=output_string.start(1) + cause.offset + 1,
            ) from cause
        return Instruction("chirp_string", text)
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
            if function_comparison_chain := function_comparison_chain_parts(
                expression, line_number,
            ):
                first_call = next(
                    (operand for operand in function_comparison_chain.operands if operand.function_name),
                    None,
                )
                return Instruction(
                    "call_chirp",
                    first_call.function_name if first_call is not None else "",
                    arguments=first_call.arguments if first_call is not None else (),
                    function_call=first_call is not None,
                    function_comparison_chain=function_comparison_chain,
                )
            if function_comparison := function_comparison_parts(expression, line_number):
                (
                    name, arguments, operator, operand, on_left, negated,
                    second_call,
                ) = function_comparison
                return Instruction(
                    "call_chirp", name, arguments=arguments, function_call=True,
                    function_comparison_operator=operator,
                    function_comparison_operand=operand,
                    function_comparison_on_left=on_left,
                    function_comparison_second_name=second_call[0] if second_call else "",
                    function_comparison_second_arguments=second_call[1] if second_call else (),
                    function_comparison_negated=negated,
                )
            logical_expression = logical_expression_parts(expression)
            logic_negated = False
            if logical_expression is None:
                logical_expression = logical_expression_not_parts(expression)
                logic_negated = logical_expression is not None
            if logical_expression is not None:
                return Instruction(
                    "chirp", expression,
                    logic=compile_logic(logical_expression, line_number),
                    logic_negated=logic_negated,
                )
            if contains_function_call_in_argument(expression, line_number):
                validate_function_argument_expression(expression, line_number)
                return Instruction(
                    "chirp", expression, function_expression=True,
                )
            if comparison_parts(expression) is not None:
                validate_expression(expression, line_number)
                return Instruction("chirp", expression)
            if logical_comparison_not_parts(expression):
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
                box = scan_box(line, source_column)
                if box is None:
                    error_offset = _box_error_source_offset(line, source_column)
                    if error_offset is not None:
                        raise CompileError((Diagnostic(
                            row,
                            error_offset + 1,
                            "expected an instruction box",
                            "Check matching brackets and string quotes.",
                        ),))
                    raise error(
                        (row, column),
                        "expected an instruction box",
                        "Check matching brackets and string quotes.",
                    )
                try:
                    instruction = parse_instruction(
                        box[0], row, experimental_functions=experimental_functions,
                        function_map=function_map,
                    )
                except CompileError as cause:
                    content = box[0]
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
                    parse_message = str(cause).removeprefix(f"line {row}: ")
                    if parse_message == "expected an instruction box" or parse_message.startswith(
                        "unsupported or invalid box"
                    ):
                        error_offset = _box_error_source_offset(line, source_column)
                        if error_offset is not None:
                            raise CompileError((Diagnostic(
                                row,
                                error_offset + 1,
                                "expected an instruction box",
                                "Check matching brackets and string quotes.",
                            ),)) from cause
                    if cause.box_offset is not None:
                        raise CompileError((Diagnostic(
                            row,
                            source_column + cause.box_offset + 1,
                            str(cause),
                            "Check the box syntax and the prototype's supported instructions.",
                        ),)) from cause
                    raise error(
                        (row, column), str(cause).removeprefix(f"line {row}: "),
                        "Check the box syntax and the prototype's supported instructions.",
                    ) from cause
                token = line[source_column:box[1]]
                if display_width is None:
                    segments = tuple((offset, offset + 1, 1) for offset in range(len(token)))
                else:
                    try:
                        segments = display_width.display_segments(token)
                    except ValueError as cause:
                        failed_cluster = getattr(cause, "cluster", None)
                        if not isinstance(failed_cluster, str):
                            failed_cluster = token
                        reason = getattr(cause, "reason", None)
                        if not isinstance(reason, str):
                            reason = str(cause)
                        points = _format_codepoints(failed_cluster)
                        unknown_width_diagnostics.append(diagnostic(
                            (row, column),
                            f"cannot determine display width for instruction box ({points}): {reason}",
                            "Use only clusters supported by the experimental Unicode 18.0 width rules.",
                        ))
                        unknown_width_rows.append(row)
                        unknown_width_rows_isolated &= (
                            not line[:source_column].strip(" ")
                            and not line[box[1]:].strip(" ")
                        )
                        break
                box_width = sum(width for _, _, width in segments)
                if box_width <= 0:
                    raise error((row, column), "instruction box has no display cells")
                boxes.append((row, column, column + box_width, instruction))
                source_positions.append((source_column, box[1]))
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
                    for offset in range(source_column, box[1]):
                        if not line[offset].isascii():
                            uncertain.setdefault(row, column + offset - source_column)
                            break
                column += box_width
                source_column = box[1]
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
                if char == "]":
                    raise error(
                        (row, column),
                        "unexpected closing bracket ']'",
                        "Remove the unmatched closing bracket.",
                    )
                if char == ")":
                    raise error(
                        (row, column),
                        "unexpected closing parenthesis ')'",
                        "Remove the unmatched closing parenthesis.",
                    )
                if char == "'":
                    raise error(
                        (row, column),
                        "single quotes are not string delimiters",
                        "Use double quotes for string literals.",
                    )
                if char == '"':
                    raise error(
                        (row, column),
                        "string literals must be inside an instruction box",
                        "Move the string literal inside a supported instruction box.",
                    )
                run_end = source_column + 1
                while run_end < len(line):
                    next_char = line[run_end]
                    if (
                        next_char == " "
                        or next_char == "["
                        or next_char in ARROWS
                        or next_char in WIRE_PORTS
                        or next_char in ("]", ")", "'", '"')
                        or line.startswith("//", run_end)
                    ):
                        break
                    run_end += 1
                run = line[source_column:run_end]
                if len(run) > 1:
                    safe_run, _ = _escape_external_content(run)
                    raise error(
                        (row, column),
                        f'unsupported map text "{safe_run}"',
                        "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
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
    def reachability_warnings() -> tuple[Diagnostic, ...]:
        seen: set[int] = set()
        pending = [starts[0]]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                pending.extend(edge.target for edge in outgoing[current])
        return tuple(
            Diagnostic(
                box[0], source_positions[index][0] + 1,
                f"unreachable box: no path from [{'function start' if function_map else 'start'}]",
                "Connect this box to the execution path, or remove it.", "warning",
            )
            for index, box in enumerate(boxes)
            if index not in seen and box[3].kind != "label"
        )

    warnings = reachability_warnings()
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
            maximum = 2 if instruction.kind in ("while", "for", "each") else 1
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
            "break", "continue",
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
    loop_index_set = {
        index for index, box in enumerate(boxes)
        if box[3].kind in ("while", "for", "each")
    }
    variable_loop_indices = {
        index for index in loop_index_set
        if boxes[index][3].kind in ("for", "each")
    }
    loop_bodies: dict[int, set[int]] = {}
    for index in loop_index_set:
        body: set[int] = set()
        pending = [
            edge.target for edge in outgoing[index] if edge.label == "true"
        ]
        while pending:
            current = pending.pop()
            if current == index or current in body:
                continue
            body.add(current)
            pending.extend(edge.target for edge in outgoing[current])
        loop_bodies[index] = body

    for control_index, (row, left, _, instruction) in enumerate(boxes):
        if instruction.kind not in ("break", "continue"):
            continue
        owners = [
            loop for loop, body in loop_bodies.items()
            if control_index in body
        ]
        if not owners:
            connection_errors.append(diagnostic(
                (row, left), f"{instruction.kind} is only valid inside a loop",
            ))
            continue
        innermost_owners = [
            loop for loop in owners
            if not any(
                other in loop_bodies[loop]
                for other in owners if other != loop
            )
        ]
        for loop in innermost_owners:
            target = loop if instruction.kind == "continue" else next(
                edge.target for edge in outgoing[loop] if edge.label == "false"
            )
            outgoing[control_index].append(Edge(target, instruction.kind))
    warnings = reachability_warnings()

    def references_variable(candidate: Instruction, name: str) -> bool:
        expressions = (
            candidate.value, *candidate.arguments,
            candidate.for_initial, candidate.for_update,
            *(
                expression
                for comparison_chain in (
                    candidate.for_initial_comparison_chain,
                    candidate.for_update_comparison_chain,
                )
                if comparison_chain is not None
                for operand in comparison_chain.operands
                for expression in (
                    operand.arguments if operand.function_name else (operand.expression,)
                )
            ),
        )
        for expression in expressions:
            unquoted = STRING_TOKEN.sub("", expression)
            for match in re.finditer(rf"\b{re.escape(name)}\b", unquoted):
                if unquoted[match.end():].lstrip(" ").startswith("("):
                    continue
                return True
        return False

    for index in variable_loop_indices:
        row, left, _, instruction = boxes[index]
        if any(
            candidate.local and candidate.name == instruction.name
            for _, _, _, candidate in boxes
        ):
            connection_errors.append(diagnostic(
                (row, left),
                f"loop variable {instruction.name} conflicts with a local variable",
            ))
        body = loop_bodies[index]
        if instruction.kind == "for" and references_variable(
            replace(instruction, value="", arguments=(), for_update=""),
            instruction.name,
        ):
            connection_errors.append(diagnostic(
                (row, left),
                f"for initialization cannot read its loop variable {instruction.name}",
            ))
        for expression in (
            instruction.value, *instruction.arguments, instruction.for_initial,
            instruction.for_update,
            *(
                expression
                for comparison_chain in (
                    instruction.for_initial_comparison_chain,
                    instruction.for_update_comparison_chain,
                )
                if comparison_chain is not None
                for operand in comparison_chain.operands
                for expression in (
                    operand.arguments if operand.function_name else (operand.expression,)
                )
            ),
        ):
            unquoted = STRING_TOKEN.sub("", expression)
            if re.search(rf"\b(?:web|🕸) +{re.escape(instruction.name)}\b", unquoted):
                connection_errors.append(diagnostic(
                    (row, left),
                    f"loop variable {instruction.name} cannot be accessed as a shared variable in its header",
                ))
                break
        for nested in body & variable_loop_indices:
            nested_instruction = boxes[nested][3]
            if nested_instruction.name == instruction.name:
                connection_errors.append(diagnostic(
                    (boxes[nested][0], boxes[nested][1]),
                    f"nested loops cannot reuse loop variable {instruction.name}",
                ))
        for body_index in body:
            body_instruction = boxes[body_index][3]
            if (
                body_instruction.kind in ("assign", "call", "value_builtin", "eat")
                and body_instruction.name == instruction.name
                and body_instruction.kind != "for"
            ):
                connection_errors.append(diagnostic(
                    (boxes[body_index][0], boxes[body_index][1]),
                    f"loop variable {instruction.name} cannot be reassigned in its body",
                ))
            for expression in (body_instruction.value, *body_instruction.arguments):
                unquoted = STRING_TOKEN.sub("", expression)
                if re.search(rf"\b(?:web|🕸) +{re.escape(instruction.name)}\b", unquoted):
                    connection_errors.append(diagnostic(
                        (boxes[body_index][0], boxes[body_index][1]),
                        f"loop variable {instruction.name} cannot be accessed as a shared variable in its body",
                    ))
                    break
        has_outer_shared = any(
            candidate.name == instruction.name
            and candidate.kind in ("assign", "call", "value_builtin", "eat")
            and candidate_index not in body
            and candidate_index != index
            and (
                not function_map
                or candidate.shared
            )
            for candidate_index, (_, _, _, candidate) in enumerate(boxes)
        )
        outside: set[int] = set()
        pending = [
            edge.target for edge in outgoing[index] if edge.label == "false"
        ]
        while pending:
            current = pending.pop()
            if current == index or current in outside:
                continue
            outside.add(current)
            pending.extend(edge.target for edge in outgoing[current])
        same_name_loop_nodes = {
            loop for loop in variable_loop_indices
            if boxes[loop][3].name == instruction.name
        }
        exempt_nodes = same_name_loop_nodes | set().union(
            *(loop_bodies[loop] for loop in same_name_loop_nodes),
        ) if same_name_loop_nodes else set()
        if not has_outer_shared:
            for outside_index in outside - exempt_nodes:
                if references_variable(boxes[outside_index][3], instruction.name):
                    connection_errors.append(diagnostic(
                        (boxes[outside_index][0], boxes[outside_index][1]),
                        f"loop variable {instruction.name} is out of scope after the loop",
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
            if boxes[cursor][3].kind in ("while", "for", "each") and edge.label == "true":
                continue
            target = edge.target
            if target in trail:
                first = min(path[trail[target]:], key=lambda node: boxes[node][:2])
                if first not in reported:
                    reported.add(first)
                    row, left, _, _ = boxes[first]
                    cycle_errors.append(diagnostic(
                        (row, left),
                        "non-caffeine-consuming cycle; graph must be acyclic after removing loop true exits",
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
                (
                    "User-defined functions require --experimental-functions."
                    if declaration.group(1) == "function"
                    else "Modules and user-defined functions are not implemented; use a single execution map."
                ),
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
                    operands = (
                        default_expression_leaf_operands(expression, row)
                        if expression else ()
                    )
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
                        if contains_function_call_in_argument(expression, row):
                            validate_function_argument_expression(expression, row)
                        else:
                            validate_function_expression(expression, row)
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
                and (
                    bool(instruction.value)
                    or instruction.function_comparison_chain is not None
                ) != returns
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
    for compiled_map, parameters, is_function_map in (
        (execution_map, (), False),
        *((function.execution_map, function.parameters, True) for function in functions),
    ):
        if is_function_map:
            for index, instruction in enumerate(compiled_map.instructions):
                if instruction.kind in ("for", "each") and any(
                    candidate.name == instruction.name
                    and not candidate.shared
                    and candidate.kind in (
                        "assign", "call", "value_builtin", "eat", "index_assign",
                    )
                    for candidate in compiled_map.instructions
                ):
                    raise CompileError((Diagnostic(
                        *compiled_map.positions[index],
                        f"for loop variable {instruction.name} conflicts with a local variable",
                    ),))
        declared_locals: set[str] = set()
        for index, instruction in enumerate(compiled_map.instructions):
            if instruction.kind in ("for", "each") and instruction.name in parameters:
                raise CompileError((Diagnostic(
                    *compiled_map.positions[index],
                    f"for loop variable {instruction.name} conflicts with a function parameter",
                ),))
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
            if (
                instruction.function_comparison_chain is not None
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
    for compiled_map in (execution_map, *(function.execution_map for function in functions)):
        for index, instruction in enumerate(compiled_map.instructions):
            line_number, _ = compiled_map.positions[index]
            nested_arguments = list(instruction.arguments)
            nested_arguments.extend(instruction.function_comparison_second_arguments)
            nested_arguments.extend(
                token for token, target in instruction.logic if target is None
            )
            nested_arguments.extend(
                token for token, target in (
                    *instruction.for_initial_logic,
                    *instruction.for_update_logic,
                ) if target is None
            )
            if instruction.function_expression:
                nested_arguments.append(instruction.value)
            if instruction.kind == "for":
                nested_arguments.extend((instruction.for_initial, instruction.for_update))
                for comparison_chain in (
                    instruction.for_initial_comparison_chain,
                    instruction.for_update_comparison_chain,
                ):
                    if comparison_chain is not None:
                        nested_arguments.extend(
                            f"{operand.function_name}({', '.join(operand.arguments)})"
                            for operand in comparison_chain.operands
                            if operand.function_name
                        )
                        nested_arguments.extend(
                            operand.expression
                            for operand in comparison_chain.operands
                            if operand.function_expression
                        )
            if instruction.function_comparison_chain is not None:
                nested_arguments.extend(
                    f"{operand.function_name}({', '.join(operand.arguments)})"
                    for operand in instruction.function_comparison_chain.operands
                    if operand.function_name
                )
                nested_arguments.extend(
                    operand.expression
                    for operand in instruction.function_comparison_chain.operands
                    if operand.function_expression
                )
            while nested_arguments:
                expression = nested_arguments.pop()
                for name, arguments, _ in function_calls_in_expression(expression, line_number):
                    function = by_name.get(name)
                    message = ""
                    if function is None:
                        message = f"undefined function: {name}"
                    elif not function.required_arguments <= len(arguments) <= len(function.parameters):
                        expected = str(len(function.parameters))
                        if function.required_arguments != len(function.parameters):
                            expected = f"{function.required_arguments} to {len(function.parameters)}"
                        message = f"function {name} expects {expected} arguments; got {len(arguments)}"
                    elif not function.returns:
                        message = f"function {name} does not return a value"
                    if message:
                        raise CompileError((Diagnostic(*compiled_map.positions[index], message),))
    for function in functions:
        for index, expression in enumerate(function.defaults):
            line_number = function.default_positions[index][0]
            for name, arguments, _ in function_calls_in_expression(expression, line_number):
                nested_function = by_name.get(name)
                message = ""
                if nested_function is None:
                    message = f"undefined function: {name}"
                elif not (
                    nested_function.required_arguments
                    <= len(arguments)
                    <= len(nested_function.parameters)
                ):
                    expected = str(len(nested_function.parameters))
                    if nested_function.required_arguments != len(nested_function.parameters):
                        expected = (
                            f"{nested_function.required_arguments} to "
                            f"{len(nested_function.parameters)}"
                        )
                    message = (
                        f"function {name} expects {expected} arguments; got {len(arguments)}"
                    )
                elif not nested_function.returns:
                    message = f"function {name} does not return a value"
                if message:
                    raise CompileError((Diagnostic(
                        *function.default_positions[index], message,
                    ),))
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
                "assign", "if", "while", "for", "each", "chirp", "return", "return_comparison",
            ):
                expressions = (instruction.value,)
            else:
                expressions = ()
            if instruction.kind == "for":
                expressions += (instruction.for_initial, instruction.for_update)
                expressions += tuple(
                    expression
                    for comparison_chain in (
                        instruction.for_initial_comparison_chain,
                        instruction.for_update_comparison_chain,
                    )
                    if comparison_chain is not None
                    for operand in comparison_chain.operands
                    for expression in (
                        operand.arguments if operand.function_name else (operand.expression,)
                    )
                )
            if instruction.function_comparison_operator:
                expressions += (instruction.function_comparison_operand,)
            if instruction.function_comparison_chain is not None:
                expressions += tuple(
                    expression
                    for operand in instruction.function_comparison_chain.operands
                    for expression in (
                        operand.arguments if operand.function_name else (operand.expression,)
                    )
                )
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


class Utf8LineReader:
    def __init__(
        self, stream: io.BufferedIOBase, *, carriage_returns: bool = True,
    ) -> None:
        self._stream = stream
        self._pending_byte: int | None = None
        self._carriage_returns = carriage_returns

    def readline(self) -> str:
        line = bytearray()
        terminated = False
        while True:
            if self._pending_byte is None:
                chunk = self._stream.read(1)
                if not chunk:
                    break
                byte = chunk[0]
            else:
                byte = self._pending_byte
                self._pending_byte = None
            if byte == 10:
                terminated = True
                break
            if byte == 13 and self._carriage_returns:
                chunk = self._stream.read(1)
                if chunk and chunk[0] != 10:
                    self._pending_byte = chunk[0]
                terminated = True
                break
            line.append(byte)
        if not line and not terminated:
            return ""
        return line.decode("utf-8") + ("\n" if terminated else "")


def wait_for_spidercam(
    step_input: TextIO | Utf8LineReader, observation: TextIO,
) -> None:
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
            error_message = (
                "stream did not contain valid UTF-8"
                if isinstance(error, UnicodeDecodeError)
                else str(error)
            )
            raise RuntimeError_(
                f"SpiderCam control I/O failed: {error_message}"
            ) from error


def execute(
    program: Program, output: TextIO, *, observation: TextIO | None = None,
    step_input: TextIO | Utf8LineReader | None = None,
    input_stream: TextIO | Utf8LineReader | None = None,
) -> int:
    if step_input is not None and observation is None:
        raise ValueError("SpiderCam stepping requires an observation stream")
    if program.uses_input and step_input is not None and input_stream is step_input:
        raise ValueError("program input and SpiderCam control require separate streams")
    variables: dict[str, RuntimeValue] = {}
    parameters: dict[str, RuntimeValue] = {}
    local_values: dict[str, RuntimeValue] = {}
    loop_values: dict[tuple[int, int, str], RuntimeValue] = {}
    for_states: set[tuple[int, int, int]] = set()
    for_condition_ready: set[tuple[int, int, int]] = set()
    each_states: dict[
        tuple[int, int, int], tuple[tuple[RuntimeValue, ...], int],
    ] = {}
    active_loops: list[tuple[int, int, int]] = []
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
        if not explicitly_shared:
            loop_key = (len(call_stack), id(execution_map), value)
            if loop_key in loop_values:
                return loop_values[loop_key]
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

    def loop_scope() -> tuple[int, int]:
        return len(call_stack), id(execution_map)

    def activate_loop(position: int) -> None:
        key = (*loop_scope(), position)
        if key not in active_loops:
            active_loops.append(key)

    def deactivate_loop(position: int) -> None:
        key = (*loop_scope(), position)
        for index in range(len(active_loops) - 1, -1, -1):
            if active_loops[index] == key:
                del active_loops[index]
                return

    def active_loop_position() -> int | None:
        scope = loop_scope()
        return next(
            (position for depth, map_id, position in reversed(active_loops)
             if (depth, map_id) == scope),
            None,
        )

    def clear_loop_state(position: int) -> None:
        scope = loop_scope()
        instruction = execution_map.instructions[position]
        state_key = (*scope, position)
        if instruction.kind == "for":
            for_states.discard(state_key)
            for_condition_ready.discard(state_key)
            loop_values.pop((*scope, instruction.name), None)
        elif instruction.kind == "each":
            each_states.pop(state_key, None)
            loop_values.pop((*scope, instruction.name), None)

    def clear_execution_scope() -> None:
        scope = loop_scope()
        for key in tuple(loop_values):
            if key[:2] == scope:
                del loop_values[key]
        for_states.difference_update({
            key for key in for_states if key[:2] == scope
        })
        for_condition_ready.difference_update({
            key for key in for_condition_ready if key[:2] == scope
        })
        for key in tuple(each_states):
            if key[:2] == scope:
                del each_states[key]
        active_loops[:] = [key for key in active_loops if key[:2] != scope]

    def condition_target(kind: str, condition: bool, position: int) -> int:
        nonlocal caffeine
        if condition and kind in ("while", "for"):
            if caffeine == 0:
                row, column = execution_map.positions[position]
                message = f"caffeine exhausted before {kind} body"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    row, column, message,
                    "Remaining caffeine: 0; this condition is true, but its body has not been entered. "
                    "Review the loop condition and updates, or increase the initial [☕ = integer] "
                    "within 0..10000 if more iterations are intended. All loops share the same supply.",
                ))
            caffeine -= 1
            activate_loop(position)
        if not condition and kind in ("while", "for"):
            deactivate_loop(position)
            clear_loop_state(position)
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
        if isinstance(value, (str, int, bool, list)):
            return value
        position = default_position if default_position is not None else execution_map.positions[current]
        hint = "Function arguments, returns, and defaults support numbers, strings, booleans, and lists."
        if default_position is not None:
            hint += f" This value occurred while evaluating the default of parameter {default_parameter_name} in function {function_name}."
        raise RuntimeError_(message, diagnostic=Diagnostic(*position, message, hint))

    def compare_values(
        left: RuntimeValue, operator: str, right: RuntimeValue, *, context: str,
    ) -> bool:
        if program.experimental_functions and operator in ("==", "!="):
            equal = runtime_values_equal(left, right)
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
        if (list_items := list_literal_parts(operand)) is not None:
            return [
                expression_value(item, shared_name, initializing_local)
                for item in list_items
            ]
        if sliced := slice_expression_parts(operand):
            base = expression_value(sliced[0], shared_name, initializing_local)
            start = (
                expression_value(sliced[1], shared_name, initializing_local)
                if sliced[1] is not None else None
            )
            end = (
                expression_value(sliced[2], shared_name, initializing_local)
                if sliced[2] is not None else None
            )
            return slice_value(base, start, end)
        if indexed := index_expression_parts(operand):
            base = expression_value(indexed[0], shared_name, initializing_local)
            index = expression_value(indexed[1], shared_name, initializing_local)
            return read_indexed_value(base, index)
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

    def logic_value(
        instruction: Instruction,
        completed_value: RuntimeValue | None = None,
    ) -> bool | None:
        shared = instruction.name if instruction.shared else ""
        local = instruction.name if instruction.local else ""
        if completed_value is None:
            index = 0
            result: RuntimeValue = False
        else:
            if instruction.function_logic_index is None:
                raise RuntimeError_("compiled logical function had no continuation")
            index = instruction.function_logic_index + 1
            result = completed_value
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
                    if contains_function_call_in_argument(
                        token, execution_map.positions[current][0],
                    ):
                        start_function_call(
                            "",
                            (token,),
                            replace(
                                instruction,
                                function_logic_index=index,
                                function_expression=True,
                            ),
                        )
                        return None
                    result = builtin_value(
                        name, split_builtin_arguments(arguments_text), shared, local,
                    )
                    if negated:
                        result = not boolean_value(result, "logical not requires a boolean value")
                else:
                    line_number = execution_map.positions[current][0]
                    function_call = function_call_expression_parts(token, line_number)
                    if function_call is not None:
                        name, arguments, negated = function_call
                        start_function_call(
                            name,
                            arguments,
                            replace(
                                instruction,
                                function_logic_index=index,
                                function_call=True,
                                function_negated=negated,
                            ),
                        )
                        return None
                    function_chain = function_comparison_chain_parts(token, line_number)
                    if function_chain is not None:
                        caller = replace(
                            instruction,
                            function_logic_index=index,
                            function_comparison_chain=function_chain,
                        )
                        result = evaluate_function_comparison_chain(caller)
                        if result is None:
                            return None
                    else:
                        result = expression_value(token, shared, local)
            index += 1
        result = boolean_value(result, "condition requires a boolean value")
        return not result if instruction.logic_negated else result

    def finish_function_logic(caller: Instruction, condition: bool) -> None:
        nonlocal current, precomputed_return
        if caller.kind == "return":
            precomputed_return = condition
        elif caller.kind == "assign":
            assign_value(caller, condition)
            current = execution_map.outgoing[current][0].target
        elif caller.kind == "for_value":
            loop_values[(*loop_scope(), caller.name)] = condition
        elif caller.kind == "chirp":
            try:
                print(format_runtime_value(condition), file=output, flush=True)
            except (OSError, UnicodeError) as error:
                if __name__ == "__main__" and output is sys.stdout:
                    sys.stdout = io.StringIO()
                raise RuntimeError_(
                    f"output failed; some output may already have been written: {error}"
                ) from error
            current = execution_map.outgoing[current][0].target
        else:
            current = condition_target(caller.kind, condition, current)

    def string_value(value: RuntimeValue, message: str) -> str:
        if isinstance(value, str):
            return value
        position = default_position if default_position is not None else execution_map.positions[current]
        raise RuntimeError_(message, diagnostic=Diagnostic(
            *position, message,
            "Use toString in a separate box to convert numbers or booleans explicitly.",
        ))

    def list_value(value: RuntimeValue, message: str) -> list[RuntimeValue]:
        if isinstance(value, list):
            return value
        position = default_position if default_position is not None else execution_map.positions[current]
        raise RuntimeError_(message, diagnostic=Diagnostic(
            *position, message,
            "Provide a list value, such as the result of split.",
        ))

    def enter_each_loop(
        instruction: Instruction, initial_value: RuntimeValue | None = None,
    ) -> None:
        nonlocal caffeine, current
        scope = len(call_stack), id(execution_map)
        state_key = (*scope, current)
        value_key = (*scope, instruction.name)
        if initial_value is not None:
            snapshot = tuple(list_value(initial_value, "each target must be a list"))
            index = 0
        else:
            state = each_states.get(state_key)
            if state is None:
                raise RuntimeError_("compiled each loop has no iteration snapshot")
            snapshot, previous_index = state
            index = previous_index + 1
        if index >= len(snapshot):
            deactivate_loop(current)
            clear_loop_state(current)
            current = next(
                edge.target for edge in execution_map.outgoing[current]
                if edge.label == "false"
            )
            return
        if caffeine == 0:
            row, column = execution_map.positions[current]
            message = "caffeine exhausted before each body"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                row, column, message,
                "Remaining caffeine: 0; a next list element exists, but its body has not been entered. "
                "Review the iteration or increase the initial [☕ = integer] within 0..10000. "
                "All loops share the same supply.",
            ))
        caffeine -= 1
        activate_loop(current)
        each_states[state_key] = snapshot, index
        loop_values[value_key] = snapshot[index]
        current = next(
            edge.target for edge in execution_map.outgoing[current]
            if edge.label == "true"
        )

    def read_indexed_value(value: RuntimeValue, index: RuntimeValue) -> RuntimeValue:
        if not isinstance(value, (str, list)):
            message = "indexing requires a string or list"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Index a string or list value.",
            ))
        if not isinstance(index, int) or isinstance(index, bool):
            message = (
                "string index requires an integer"
                if isinstance(value, str) else "list index requires an integer"
            )
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Use a numeric integer index.",
            ))
        length = len(value)
        if index < 0 or index >= length:
            message = "string index out of range" if isinstance(value, str) else "list index out of range"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                f"Indices start at 0 and must be less than the {('string' if isinstance(value, str) else 'list')} length.",
            ))
        if isinstance(value, str):
            return value[index]
        return value[index]

    def slice_value(
        value: RuntimeValue, start: RuntimeValue | None, end: RuntimeValue | None,
    ) -> RuntimeValue:
        if isinstance(value, str):
            length = len(value)
        elif isinstance(value, list):
            length = len(value)
        else:
            message = "slicing requires a string or list"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Slice a string or list value.",
            ))
        for endpoint, label in ((start, "start"), (end, "end")):
            if endpoint is not None and (
                not isinstance(endpoint, int) or isinstance(endpoint, bool)
            ):
                message = f"slice {label} requires an integer"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    f"Pass an integer as the slice {label} index.",
                ))
            if endpoint is not None and endpoint < 0:
                message = f"slice {label} must be nonnegative"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Slice indices are zero-based and must be at least zero.",
                ))
        start_index = min(start, length) if start is not None else 0
        end_index = min(end, length) if end is not None else length
        if isinstance(value, str):
            return value[start_index:end_index]
        return value[start_index:end_index]

    def set_list_index(
        value: RuntimeValue, index: RuntimeValue, replacement: RuntimeValue,
    ) -> None:
        items = list_value(value, "indexed assignment requires a list")
        if not isinstance(index, int) or isinstance(index, bool):
            message = "list index requires an integer"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Use a numeric integer index.",
            ))
        if index < 0 or index >= len(items):
            message = "list index out of range"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "List indices start at 0 and must be less than the list length.",
            ))
        items[index] = replacement

    def remove_list_index(value: RuntimeValue, index: RuntimeValue) -> RuntimeValue:
        items = list_value(value, "removeAt requires a list")
        if not isinstance(index, int) or isinstance(index, bool):
            message = "list index requires an integer"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Use a numeric integer index.",
            ))
        if index < 0 or index >= len(items):
            message = "list index out of range"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "List indices start at 0 and must be less than the list length.",
            ))
        return items.pop(index)

    def pop_list_value(value: RuntimeValue) -> RuntimeValue:
        items = list_value(value, "pop requires a list")
        if not items:
            message = "pop requires a non-empty list"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Pass a non-empty list to pop(items).",
            ))
        return items.pop()

    def shift_list_value(value: RuntimeValue) -> RuntimeValue:
        items = list_value(value, "shift requires a list")
        try:
            return items.pop(0)
        except IndexError:
            message = "shift requires a non-empty list"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Pass a non-empty list to shift(items).",
            ))

    def sort_list(value: RuntimeValue, *, descending: bool = False) -> None:
        name = "sortDescending" if descending else "sort"
        items = list_value(value, f"{name} requires a list")
        if (
            any(type(item) not in (int, str) for item in items)
            or len({type(item) for item in items}) > 1
        ):
            message = f"{name} requires a list containing only numbers or only strings"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
                "Pass a list containing only numbers or only strings, without mixing types.",
            ))
        items.sort(reverse=descending)

    def find_list_index(
        value: RuntimeValue, target: RuntimeValue, *, name: str = "find",
        last: bool = False,
    ) -> int:
        items = list_value(value, f"{name} requires a list")
        snapshot = items[:]
        indexes = range(len(snapshot) - 1, -1, -1) if last else range(len(snapshot))
        for index in indexes:
            item = snapshot[index]
            if runtime_values_equal(item, target):
                return index
        return -1

    def remove_list_value(items: list[RuntimeValue], target: RuntimeValue) -> None:
        for index, item in enumerate(items):
            if runtime_values_equal(item, target):
                del items[index]
                return
        message = "removeValue could not find a matching value"
        raise RuntimeError_(message, diagnostic=Diagnostic(
            *execution_map.positions[current], message,
            "Pass a value that is present in the list to removeValue(items, value).",
        ))

    def validate_builtin_argument_value(
        name: str, index: int, value: RuntimeValue,
    ) -> None:
        if name in ("containsText", "startsWith", "endsWith", "findText", "findTextLast"):
            string_value(value, f"{name} requires two strings")
        elif name == "replace":
            if index == 0:
                string_value(value, "replace requires three strings")
            elif index == 1:
                old = string_value(value, "replace requires three strings")
                if not old:
                    message = "replace old must not be empty"
                    raise RuntimeError_(message, diagnostic=Diagnostic(
                        *execution_map.positions[current], message,
                        "Provide a nonempty string to replace. An empty replacement string is allowed for deletion.",
                    ))
            else:
                string_value(value, "replace requires three strings")
        elif name == "substring":
            if index == 0:
                string_value(value, "substring requires a string as its first argument")
            else:
                label = "start" if index == 1 else "end"
                number = numeric_value(value, f"substring {label} requires an integer")
                if number < 0:
                    message = f"substring {label} must be nonnegative"
                    raise RuntimeError_(message, diagnostic=Diagnostic(
                        *execution_map.positions[current], message,
                        "Start is included and end is excluded. Indices beyond the string length "
                        "are clamped to its length; negative indices are not supported.",
                    ))
        elif name == "normalizeNFC":
            string_value(value, "normalizeNFC requires a string")
        elif name == "toUpper":
            string_value(value, "toUpper requires a string")
        elif name == "toLower":
            string_value(value, "toLower requires a string")
        elif name == "split":
            string_value(value, "split requires two strings")
        elif name == "join":
            if index == 0 and not isinstance(value, list):
                message = "join requires a list of strings"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Pass a list returned by split as the first argument.",
                ))
            if index == 1:
                string_value(value, "join separator requires a string")
        elif name == "copyList":
            list_value(value, "copyList requires a list")
        elif name == "pop":
            list_value(value, "pop requires a list")
        elif name == "shift":
            list_value(value, "shift requires a list")
        elif name == "removeAt":
            if index == 0:
                list_value(value, "removeAt requires a list")
            elif not isinstance(value, int) or isinstance(value, bool):
                message = "list index requires an integer"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Use a numeric integer index.",
                ))
        elif name in ("find", "findLast", "contains") and index == 0:
            list_value(value, f"{name} requires a list")

    def builtin_value_from_values(
        name: str, values: tuple[RuntimeValue, ...],
    ) -> RuntimeValue:
        value = values[0]
        if name in ("containsText", "startsWith", "endsWith", "findText", "findTextLast"):
            text = string_value(value, f"{name} requires two strings")
            part = string_value(values[1], f"{name} requires two strings")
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
            old = string_value(values[1], "replace requires three strings")
            replacement = string_value(values[2], "replace requires three strings")
            return text.replace(old, replacement)
        if name == "substring":
            text = string_value(value, "substring requires a string as its first argument")
            start = numeric_value(values[1], "substring start requires an integer")
            end = numeric_value(values[2], "substring end requires an integer")
            return text[start:end]
        if name == "toString":
            return to_string_value(value)
        if name == "toUpper":
            return string_value(value, "toUpper requires a string").upper()
        if name == "toLower":
            return string_value(value, "toLower requires a string").lower()
        if name == "normalizeNFC":
            text = string_value(value, "normalizeNFC requires a string")
            try:
                normalizer = importlib.import_module("pyunormalize")
            except ImportError as error:
                message = "normalizeNFC requires pyunormalize 18.0.0"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Install it with: python3 -m pip install pyunormalize==18.0.0",
                )) from error
            if getattr(normalizer, "UNICODE_VERSION", None) != "18.0.0":
                message = "normalizeNFC requires Unicode 18.0.0 normalization data"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Install pyunormalize==18.0.0 to use normalizeNFC.",
                ))
            return normalizer.NFC(text)
        if name == "split":
            text = string_value(value, "split requires two strings")
            separator = string_value(values[1], "split requires two strings")
            return list(text) if separator == "" else text.split(separator)
        if name == "join":
            items = value
            if not isinstance(items, list):
                message = "join requires a list of strings"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Pass a list returned by split as the first argument.",
                ))
            separator = string_value(values[1], "join separator requires a string")
            if not all(isinstance(item, str) for item in items):
                message = "join requires a list of strings"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Only string elements can be joined.",
                ))
            return separator.join(item for item in items if isinstance(item, str))
        if name == "copyList":
            return list(list_value(value, "copyList requires a list"))
        if name == "pop":
            return pop_list_value(value)
        if name == "shift":
            return shift_list_value(value)
        if name == "removeAt":
            return remove_list_index(value, values[1])
        if name == "contains":
            return find_list_index(value, values[1], name=name) != -1
        if name in ("find", "findLast"):
            return find_list_index(
                value, values[1], name=name, last=name == "findLast",
            )
        if name in ("trim", "length"):
            if name == "length" and isinstance(value, list):
                return len(value)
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

    def builtin_value(
        name: str, arguments: tuple[str, ...], shared_name: str = "", initializing_local: str = "",
    ) -> RuntimeValue:
        values: list[RuntimeValue] = []
        for index, argument in enumerate(arguments):
            value = expression_value(
                unwrap_outer_parentheses(argument), shared_name, initializing_local,
            )
            validate_builtin_argument_value(name, index, value)
            values.append(value)
        return builtin_value_from_values(name, tuple(values))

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

    def continue_function_defaults(function: Function, start_index: int) -> None:
        nonlocal local_names, default_position, default_parameter_name
        for index in range(start_index, len(function.parameters)):
            default_position = function.default_positions[index]
            default_parameter_name = function.parameters[index]
            expression = function.defaults[index]
            nested_call = function_call_expression_parts(
                expression, execution_map.positions[current][0],
            )
            if nested_call is not None and not nested_call[2]:
                default_position = None
                default_parameter_name = ""
                start_function_call(
                    nested_call[0],
                    nested_call[1],
                    Instruction(kind="default_call", default_parameter_index=index),
                )
                return
            if contains_function_call_in_argument(
                expression, function.default_positions[index][0],
            ):
                start_function_call(
                    "",
                    (expression,),
                    Instruction(kind="default_expression", default_parameter_index=index),
                )
                return
            parameters[default_parameter_name] = function_value(
                expression_value(expression),
                "parameter default requires a number, string, or boolean",
            )
        default_position = None
        default_parameter_name = ""
        local_names = function.execution_map.local_names

    def invoke_function(
        name: str, arguments: tuple[RuntimeValue, ...], caller: Instruction,
    ) -> None:
        nonlocal execution_map, current, parameters, local_values, function_name
        nonlocal local_names
        if len(call_stack) >= MAX_CALL_DEPTH:
            message = f"function call depth exceeds {MAX_CALL_DEPTH}"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                *execution_map.positions[current], message,
            ))
        function = functions[name]
        call_stack.append((
            execution_map, current, parameters, local_values, function_name, caller,
        ))
        parameters = dict(zip(function.parameters, arguments))
        local_values = {}
        function_name = function.name
        execution_map = function.execution_map
        local_names = frozenset()
        current = execution_map.start
        continue_function_defaults(function, len(arguments))

    def start_function_call(
        name: str,
        argument_expressions: tuple[str, ...],
        caller: Instruction,
        *,
        argument_index: int = 0,
        argument_values: tuple[RuntimeValue, ...] = (),
        argument_frames: tuple[FunctionArgumentFrame, ...] = (),
        completed_value: RuntimeValue | None = None,
    ) -> None:
        nonlocal default_position, default_parameter_name
        resolved = list(argument_values)
        frames = list(argument_frames)

        def finish_call() -> None:
            nonlocal current, default_position, default_parameter_name, precomputed_return
            if caller.function_expression and not caller.pending_function_calls:
                if len(resolved) != 1:
                    raise RuntimeError_("compiled value expression did not produce one value")
                value = function_value(
                    resolved[0],
                    "function return requires a number, string, or boolean"
                    if caller.kind == "return"
                    else "function expression requires a number, string, or boolean",
                )
                if caller.function_comparison_chain is not None:
                    condition = evaluate_function_comparison_chain(caller, value)
                    if condition is None:
                        return
                    finish_function_comparison_chain(caller, condition)
                    return
                if caller.function_logic_index is not None:
                    condition = boolean_value(value, "condition requires a boolean value")
                    logic_caller = replace(
                        caller,
                        function_expression=False,
                        function_call=False,
                        function_negated=False,
                    )
                    logical_result = logic_value(logic_caller, condition)
                    if logical_result is not None:
                        finish_function_logic(logic_caller, logical_result)
                    return
                if caller.kind in ("if", "while", "for"):
                    finish_function_logic(
                        caller, boolean_value(value, "condition requires a boolean value"),
                    )
                    return
                if caller.kind == "for_value":
                    loop_values[(*loop_scope(), caller.name)] = value
                    return
                if caller.kind == "each":
                    enter_each_loop(caller, value)
                    return
                if caller.kind == "assign":
                    assign_value(caller, value)
                elif caller.kind == "chirp":
                    try:
                        print(format_runtime_value(value), file=output, flush=True)
                    except (OSError, UnicodeError) as error:
                        if __name__ == "__main__" and output is sys.stdout:
                            sys.stdout = io.StringIO()
                        raise RuntimeError_(
                            f"output failed; some output may already have been written: {error}"
                        ) from error
                elif caller.kind == "return":
                    precomputed_return = value
                    return
                elif caller.kind != "evaluate":
                    raise RuntimeError_("compiled value expression has an unsupported caller")
                current = execution_map.outgoing[current][0].target
                return
            if caller.kind != "default_expression" or caller.pending_function_calls:
                invoke_function(name, tuple(resolved), caller)
                return
            if caller.default_parameter_index is None or len(resolved) != 1:
                raise RuntimeError_("compiled default expression did not produce one value")
            function = functions[function_name]
            index = caller.default_parameter_index
            default_position = function.default_positions[index]
            default_parameter_name = function.parameters[index]
            parameters[default_parameter_name] = function_value(
                resolved[0],
                "parameter default requires a number, string, or boolean",
            )
            continue_function_defaults(function, index + 1)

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

        completed = completed_value
        suspended = False

        def evaluate_expression(expression: str) -> None:
            nonlocal completed, suspended
            terms = function_argument_addition_parts(expression)
            if terms is not None:
                frames.append(FunctionArgumentFrame("add", terms))
                return
            if (list_items := list_literal_parts(expression)) is not None:
                frames.append(FunctionArgumentFrame("list", list_items))
                return
            if sliced := slice_expression_parts(expression):
                parts = (sliced[0],) + tuple(
                    endpoint for endpoint in sliced[1:] if endpoint is not None
                )
                frames.append(FunctionArgumentFrame(
                    "slice", parts,
                    name=("1" if sliced[1] is not None else "0")
                    + ("1" if sliced[2] is not None else "0"),
                ))
                return
            predicate = logical_predicate_parts(expression)
            if predicate is not None and predicate[2]:
                arguments = tuple(
                    unwrap_outer_parentheses(argument)
                    for argument in split_builtin_arguments(predicate[1])
                )
                frames.append(FunctionArgumentFrame(
                    "builtin", arguments, name=predicate[0], negated=True,
                ))
                return
            builtin = value_builtin_call_parts(unwrap_outer_parentheses(expression))
            if builtin is not None:
                arguments = tuple(
                    unwrap_outer_parentheses(argument)
                    for argument in split_builtin_arguments(builtin[1])
                )
                frames.append(FunctionArgumentFrame(
                    "builtin", arguments, name=builtin[0],
                ))
                return
            nested_call = function_call_expression_parts(
                expression, execution_map.positions[current][0],
            )
            if nested_call is not None:
                nested_name, nested_arguments, negated = nested_call
                if negated:
                    raise RuntimeError_("compiled function argument was unexpectedly negated")
                continuation = FunctionCallContinuation(
                    name, argument_expressions, argument_index, tuple(resolved), tuple(frames),
                )
                pending = replace(
                    caller,
                    pending_function_calls=caller.pending_function_calls + (continuation,),
                )
                if caller.kind == "default_expression":
                    default_position = None
                    default_parameter_name = ""
                start_function_call(nested_name, nested_arguments, pending)
                suspended = True
                return
            completed = expression_operand_value(
                expression, caller.name if caller.shared else "",
                caller.name if caller.local else "",
            )

        def finish_frame(frame: FunctionArgumentFrame) -> RuntimeValue:
            if frame.kind == "add":
                if frame.value is None:
                    raise RuntimeError_("compiled function argument addition was empty")
                return frame.value
            if frame.kind == "list":
                return list(frame.values)
            if frame.kind == "slice":
                value = frame.values[0]
                value_index = 1
                start = None
                end = None
                if frame.name[0] == "1":
                    start = frame.values[value_index]
                    value_index += 1
                if frame.name[1] == "1":
                    end = frame.values[value_index]
                return slice_value(value, start, end)
            value = builtin_value_from_values(frame.name, frame.values)
            if frame.negated:
                return not boolean_value(value, "logical not requires a boolean value")
            return value

        while True:
            if completed is not None:
                if frames:
                    frame = frames[-1]
                    if frame.kind == "add":
                        frame = replace(frame, value=add_values(frame.value, completed))
                    elif frame.kind == "list":
                        frame = replace(frame, values=frame.values + (completed,))
                    elif frame.kind == "slice":
                        frame = replace(frame, values=frame.values + (completed,))
                    else:
                        validate_builtin_argument_value(
                            frame.name, frame.index - 1, completed,
                        )
                        frame = replace(frame, values=frame.values + (completed,))
                    if frame.index == len(frame.expressions):
                        frames.pop()
                        completed = finish_frame(frame)
                    else:
                        frames[-1] = frame
                        completed = None
                else:
                    resolved.append(function_value(
                        completed,
                        "parameter default requires a number, string, or boolean"
                        if caller.kind == "default_expression" and not caller.pending_function_calls
                        else "function return requires a number, string, or boolean"
                        if caller.function_expression and caller.kind == "return"
                        else "function argument requires a number, string, or boolean",
                    ))
                    argument_index += 1
                    if argument_index == len(argument_expressions):
                        finish_call()
                        return
                    evaluate_expression(argument_expressions[argument_index])
                    if suspended:
                        return
                    completed = None
                continue
            if not frames:
                if argument_index == len(argument_expressions):
                    finish_call()
                    return
                evaluate_expression(argument_expressions[argument_index])
                if suspended:
                    return
                continue
            frame = frames[-1]
            if frame.index == len(frame.expressions):
                frames.pop()
                completed = finish_frame(frame)
                continue
            expression = frame.expressions[frame.index]
            frames[-1] = replace(frame, index=frame.index + 1)
            evaluate_expression(expression)
            if suspended:
                return

    def resume_function_call(caller: Instruction, returned: RuntimeValue | None) -> None:
        if returned is None:
            raise RuntimeError_("compiled nested function argument did not return a value")
        if caller.kind == "default_expression":
            if caller.default_parameter_index is None:
                raise RuntimeError_("compiled default expression has no parameter index")
            function = functions[function_name]
            index = caller.default_parameter_index
            default_position = function.default_positions[index]
            default_parameter_name = function.parameters[index]
        continuation = caller.pending_function_calls[-1]
        clean_caller = replace(
            caller,
            pending_function_calls=caller.pending_function_calls[:-1],
        )
        start_function_call(
            continuation.name,
            continuation.arguments,
            clean_caller,
            argument_index=continuation.argument_index,
            argument_values=continuation.argument_values,
            argument_frames=continuation.argument_frames,
            completed_value=returned,
        )

    def evaluate_function_comparison_chain(
        caller: Instruction, completed_value: RuntimeValue | None = None,
    ) -> bool | None:
        chain = caller.function_comparison_chain
        if chain is None:
            raise RuntimeError_("compiled function comparison chain is missing")
        index = caller.function_comparison_chain_index
        previous = caller.function_comparison_chain_previous
        context = (
            "condition"
            if caller.kind in ("if", "while", "for", "for_value")
            else "comparison"
        )
        shared_name = caller.name if caller.shared else ""
        initializing_local = caller.name if caller.local else ""

        def consume(value: RuntimeValue) -> bool | None:
            nonlocal index, previous
            if previous is not None and not compare_values(
                previous, chain.operators[index - 1], value, context=context,
            ):
                return chain.negated
            previous = value
            index += 1
            return None

        if completed_value is not None:
            result = consume(completed_value)
            if result is not None:
                return result
        while index < len(chain.operands):
            operand = chain.operands[index]
            if operand.function_name:
                start_function_call(
                    operand.function_name,
                    operand.arguments,
                    replace(
                        caller,
                        function_comparison_chain_index=index,
                        function_comparison_chain_previous=previous,
                    ),
                )
                return None
            if operand.function_expression:
                start_function_call(
                    "",
                    (operand.expression,),
                    replace(
                        caller,
                        function_comparison_chain_index=index,
                        function_comparison_chain_previous=previous,
                        function_expression=True,
                    ),
                )
                return None
            value = expression_value(operand.expression, shared_name, initializing_local)
            result = consume(value)
            if result is not None:
                return result
        return not chain.negated

    def finish_function_comparison_chain(caller: Instruction, condition: bool) -> None:
        nonlocal current, precomputed_return
        if caller.function_logic_index is not None:
            logic_caller = replace(
                caller,
                function_call=False,
                function_expression=False,
                function_negated=False,
                function_comparison_chain=None,
                function_comparison_chain_index=0,
                function_comparison_chain_previous=None,
            )
            logical_result = logic_value(logic_caller, condition)
            if logical_result is None:
                return
            finish_function_logic(logic_caller, logical_result)
        elif caller.kind == "return_comparison":
            precomputed_return = condition
        elif caller.kind == "assign":
            assign_value(caller, condition)
            current = execution_map.outgoing[current][0].target
        elif caller.kind == "for_value":
            loop_values[(*loop_scope(), caller.name)] = condition
        elif caller.kind == "call_chirp":
            try:
                print(format_runtime_value(condition), file=output, flush=True)
            except (OSError, UnicodeError) as error:
                if __name__ == "__main__" and output is sys.stdout:
                    sys.stdout = io.StringIO()
                raise RuntimeError_(
                    f"output failed; some output may already have been written: {error}"
                ) from error
            current = execution_map.outgoing[current][0].target
        else:
            current = condition_target(caller.kind, condition, current)

    precomputed_return: RuntimeValue | None = None
    safe_display_notice_pending = observation is not None and any(
        _escape_external_content(line)[1] for line in program.source_lines
    )
    display_mode_notice_pending = (
        observation is not None and program.coordinate_mode == "display"
    )
    while True:
        instruction = execution_map.instructions[current]
        edges = execution_map.outgoing[current]
        completing_precomputed_return = precomputed_return is not None
        if observation is not None and not completing_precomputed_return:
            step += 1
            show_spidercam(
                program,
                current,
                step,
                caffeine,
                {name: value for name, value in variables.items() if name not in local_names}
                | parameters | local_values
                | {
                    name: value
                    for (depth, map_id, name), value in loop_values.items()
                    if depth == len(call_stack) and map_id == id(execution_map)
                },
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
        if (
            step_input is not None and observation is not None
            and instruction.kind != "end" and not completing_precomputed_return
        ):
            wait_for_spidercam(step_input, observation)
        if instruction.kind == "each":
            state_key = (len(call_stack), id(execution_map), current)
            if state_key in each_states:
                enter_each_loop(instruction)
                continue
        if instruction.kind == "for":
            scope = len(call_stack), id(execution_map)
            state_key = (*scope, current)
            value_key = (*scope, instruction.name)
            if state_key in for_condition_ready:
                for_condition_ready.remove(state_key)
            else:
                is_update = state_key in for_states
                expression = (
                    instruction.for_update
                    if is_update else instruction.for_initial
                )
                logic = (
                    instruction.for_update_logic
                    if is_update else instruction.for_initial_logic
                )
                comparison_chain = (
                    instruction.for_update_comparison_chain
                    if is_update else instruction.for_initial_comparison_chain
                )
                logic_negated = (
                    instruction.for_update_logic_negated
                    if is_update else instruction.for_initial_logic_negated
                )
                if comparison_chain is not None:
                    for_states.add(state_key)
                    for_condition_ready.add(state_key)
                    comparison_value = evaluate_function_comparison_chain(Instruction(
                        "for_value",
                        expression,
                        name=instruction.name,
                        function_comparison_chain=comparison_chain,
                    ))
                    if comparison_value is None:
                        continue
                    for_condition_ready.remove(state_key)
                    loop_values[value_key] = comparison_value
                elif logic:
                    for_states.add(state_key)
                    for_condition_ready.add(state_key)
                    logical_value = logic_value(Instruction(
                        "for_value",
                        expression,
                        name=instruction.name,
                        logic=logic,
                        logic_negated=logic_negated,
                    ))
                    if logical_value is None:
                        continue
                    for_condition_ready.remove(state_key)
                    loop_values[value_key] = logical_value
                elif contains_function_call_in_argument(
                    expression, execution_map.positions[current][0],
                ):
                    for_states.add(state_key)
                    for_condition_ready.add(state_key)
                    start_function_call(
                        "",
                        (expression,),
                        Instruction(
                            "for_value",
                            expression,
                            name=instruction.name,
                            function_expression=True,
                        ),
                    )
                    continue
                else:
                    loop_values[value_key] = expression_value(expression)
                for_states.add(state_key)
        if instruction.function_expression and precomputed_return is None:
            start_function_call("", (instruction.value,), instruction)
            continue
        if instruction.kind in ("break", "continue"):
            loop_position = active_loop_position()
            if loop_position is None:
                raise RuntimeError_(
                    f"compiled {instruction.kind} has no active loop in this execution scope",
                )
            if instruction.kind == "continue":
                current = loop_position
            else:
                deactivate_loop(loop_position)
                clear_loop_state(loop_position)
                current = next(
                    edge.target for edge in execution_map.outgoing[loop_position]
                    if edge.label == "false"
                )
            continue
        if instruction.kind == "return" and instruction.logic and precomputed_return is None:
            logical_result = logic_value(instruction)
            if logical_result is None:
                continue
            precomputed_return = logical_result
            continue
        if instruction.kind in ("return", "end") or precomputed_return is not None:
            returned = precomputed_return
            precomputed_return = None
            if returned is None:
                returned = function_value(
                    expression_value(instruction.value),
                    "function return requires a number, string, or boolean",
                ) if instruction.value else None
            clear_execution_scope()
            execution_map, current, parameters, local_values, function_name, caller = call_stack.pop()
            local_names = (
                frozenset()
                if caller.kind in ("default_call", "default_expression")
                else execution_map.local_names
            )
            if caller.pending_function_calls:
                resume_function_call(caller, returned)
                continue
            if caller.kind == "default_call":
                if returned is None or caller.default_parameter_index is None:
                    raise RuntimeError_("compiled default function call did not return a value")
                function = functions[function_name]
                index = caller.default_parameter_index
                default_position = function.default_positions[index]
                default_parameter_name = function.parameters[index]
                parameters[default_parameter_name] = function_value(
                    returned,
                    "parameter default requires a number, string, or boolean",
                )
                continue_function_defaults(function, index + 1)
                continue
            if caller.function_comparison_chain is not None:
                if returned is None:
                    raise RuntimeError_("compiled function comparison did not return a value")
                condition = evaluate_function_comparison_chain(caller, returned)
                if condition is None:
                    continue
                finish_function_comparison_chain(caller, condition)
                continue
            if (
                caller.function_comparison_second_name
                and not caller.function_comparison_second_call
            ):
                if returned is None:
                    raise RuntimeError_("compiled function comparison did not return a value")
                second_caller = replace(
                    caller,
                    function_comparison_value=returned,
                    function_comparison_second_call=True,
                )
                start_function_call(
                    caller.function_comparison_second_name,
                    caller.function_comparison_second_arguments,
                    second_caller,
                )
                continue
            if caller.function_logic_index is not None:
                if returned is None:
                    raise RuntimeError_("compiled logical function did not return a value")
                value = boolean_value(returned, "condition requires a boolean value")
                if caller.function_negated:
                    value = not value
                logical_result = logic_value(caller, value)
                if logical_result is not None:
                    finish_function_logic(caller, logical_result)
                continue
            while caller.kind in ("return_call", "return_comparison"):
                if returned is None:
                    raise RuntimeError_("compiled return call did not return a value")
                if caller.function_comparison_operator:
                    if caller.function_comparison_second_call:
                        if caller.function_comparison_value is None:
                            raise RuntimeError_("compiled return comparison was not prepared")
                        left, right = caller.function_comparison_value, returned
                    elif caller.function_comparison_on_left:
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
                clear_execution_scope()
                execution_map, current, parameters, local_values, function_name, caller = (
                    call_stack.pop()
                )
                local_names = execution_map.local_names
            if caller.function_comparison_operator:
                if returned is None:
                    raise RuntimeError_("compiled function did not return a value")
                if caller.function_comparison_second_call:
                    if caller.function_comparison_value is None:
                        raise RuntimeError_("compiled function comparison was not prepared")
                    left, right = caller.function_comparison_value, returned
                elif caller.function_comparison_on_left:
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
            elif caller.function_call and caller.kind in ("if", "while", "for"):
                if returned is None:
                    raise RuntimeError_("compiled condition function did not return a value")
                condition = boolean_value(returned, "condition requires a boolean value")
                if caller.function_negated:
                    condition = not condition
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
        if instruction.function_comparison_chain is not None:
            condition = evaluate_function_comparison_chain(instruction)
            if condition is None:
                continue
            if instruction.kind == "return_comparison":
                precomputed_return = condition
                continue
            if instruction.kind == "assign":
                assign_value(instruction, condition)
                current = execution_map.outgoing[current][0].target
            elif instruction.kind == "call_chirp":
                try:
                    print(format_runtime_value(condition), file=output, flush=True)
                except (OSError, UnicodeError) as error:
                    if __name__ == "__main__" and output is sys.stdout:
                        sys.stdout = io.StringIO()
                    raise RuntimeError_(
                        f"output failed; some output may already have been written: {error}"
                    ) from error
                current = execution_map.outgoing[current][0].target
            else:
                current = condition_target(instruction.kind, condition, current)
            continue
        if instruction.kind in (
            "call", "call_chirp", "return_call", "return_comparison",
        ) or instruction.function_call:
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
            start_function_call(instruction.value, instruction.arguments, caller)
            continue
        if instruction.kind == "assign":
            value = logic_value(instruction) if instruction.logic else expression_value(
                instruction.value,
                instruction.name if instruction.shared else "",
                instruction.name if instruction.local else "",
            )
            if value is None:
                continue
            assign_value(instruction, value)
        elif instruction.kind == "value_builtin":
            result = builtin_value(
                instruction.value, instruction.arguments, instruction.name if instruction.shared else "",
                instruction.name if instruction.local else "",
            )
            if instruction.name:
                assign_value(instruction, result)
        elif instruction.kind == "push":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "push requires a list as its first argument",
            )
            pushed_value = expression_value(instruction.arguments[1])
            items.append(pushed_value)
        elif instruction.kind == "unshift":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "unshift requires a list as its first argument",
            )
            pushed_value = expression_value(instruction.arguments[1])
            items.insert(0, pushed_value)
        elif instruction.kind == "removeValue":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "removeValue requires a list as its first argument",
            )
            target = expression_value(instruction.arguments[1])
            remove_list_value(items, target)
        elif instruction.kind == "reverse":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "reverse requires a list",
            )
            items.reverse()
        elif instruction.kind == "clear":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "clear requires a list",
            )
            items.clear()
        elif instruction.kind == "insert":
            items = list_value(
                expression_value(instruction.arguments[0]),
                "insert requires a list as its first argument",
            )
            index = expression_value(instruction.arguments[1])
            if not isinstance(index, int) or isinstance(index, bool):
                message = "list index requires an integer"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Use a numeric integer index.",
                ))
            if index < 0 or index > len(items):
                message = "list index out of range"
                raise RuntimeError_(message, diagnostic=Diagnostic(
                    *execution_map.positions[current], message,
                    "Insertion indices start at 0 and may equal the list length.",
                ))
            inserted_value = expression_value(instruction.arguments[2])
            items.insert(index, inserted_value)
        elif instruction.kind in ("sort", "sortDescending"):
            sort_list(
                expression_value(instruction.arguments[0]),
                descending=instruction.kind == "sortDescending",
            )
        elif instruction.kind == "index_assign":
            indexed = index_expression_parts(instruction.name)
            if indexed is None:
                raise RuntimeError_("invalid compiled indexed assignment")
            base = expression_value(indexed[0])
            index = expression_value(indexed[1])
            replacement = expression_value(instruction.value)
            set_list_index(base, index, replacement)
        elif instruction.kind == "eat":
            hint = "No input value was assigned."
            if input_stream is None:
                message = "program input stream is required for eat"
                raise RuntimeError_(message, diagnostic=Diagnostic(*execution_map.positions[current], message, hint))
            try:
                line = "" if input_ended else input_stream.readline()
            except (OSError, UnicodeError) as error:
                error_message = (
                    f"input is not valid UTF-8 at byte {error.start + 1}"
                    if isinstance(error, UnicodeDecodeError)
                    else str(error)
                )
                message = f"input failed: {error_message}"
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
        elif instruction.kind in ("while", "if", "for"):
            if instruction.logic:
                condition = logic_value(instruction)
                if condition is None:
                    continue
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
                    if value is None:
                        continue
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
    for index, argument in enumerate(option_arguments):
        if argument == "--input-file=" or (
            argument == "--input-file"
            and index + 1 < len(option_arguments)
            and option_arguments[index + 1] == ""
        ):
            parser.error("--input-file requires a non-empty path")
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
        standard_input: TextIO | Utf8LineReader = sys.stdin
        stdin_buffer = getattr(sys.stdin, "buffer", None)
        if isinstance(stdin_buffer, io.BufferedIOBase):
            standard_input = Utf8LineReader(
                stdin_buffer, carriage_returns=not args.spidercam_step,
            )
        input_file_bytes = None
        if args.input_file:
            input_file_bytes = args.input_file[0].read_bytes()
            try:
                input_file_bytes.decode("utf-8")
            except UnicodeDecodeError as error:
                message = (
                    f"input file {safe_display(str(args.input_file[0]))} "
                    f"is not valid UTF-8 at byte {error.start + 1}"
                )
                if not report_error(message, sys.stderr):
                    return 1
                return 2
        with ExitStack() as stack:
            input_stream = (
                stack.enter_context(io.TextIOWrapper(
                    io.BytesIO(input_file_bytes), encoding="utf-8", newline=None,
                ))
                if input_file_bytes is not None else standard_input
            )
            execute(
                program, sys.stdout,
                observation=sys.stderr if args.spidercam or args.spidercam_step else None,
                step_input=standard_input if args.spidercam_step else None,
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
