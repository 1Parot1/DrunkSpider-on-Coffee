"""First, deliberately limited DrunkSpider execution slice."""

import argparse
import re
import sys
from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from difflib import get_close_matches
from pathlib import Path
from typing import TextIO


IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"
INTEGER = r"[0-9]+"
VALUE = rf"(?:{INTEGER}|{IDENTIFIER})"
CONFIG = re.compile(r"\[☕ *= *([0-9]+) *\]")
BOX = re.compile(r'\[((?:"(?:[^"\\]|\\.)*"|[^\[\]"])*)\]')
EXPRESSION = rf"{VALUE}(?: *\+ *{VALUE})?"
ASSIGN = re.compile(rf"(?:(?:🕸|web) +)?({IDENTIFIER}) *= *({EXPRESSION})")
COMPARISON = re.compile(rf"({VALUE}) *(<=|>=|==|!=|<|>) *({VALUE})")
CONDITIONAL = re.compile(r"(while|if) *\( *(.*?) *\)")
CHIRP = re.compile(rf"chirp\( *({VALUE}) *\)")
CHIRP_STRING = re.compile(r'chirp\( *("(?:[^"\\]|\\.)*") *\)')
ARROWS = {"→": (0, 1), "←": (0, -1), "↓": (1, 0), "↑": (-1, 0)}
WIRE_PORTS = {
    "─": ((0, -1), (0, 1)),
    "│": ((-1, 0), (1, 0)),
    "┌": ((0, 1), (1, 0)),
    "┐": ((0, -1), (1, 0)),
    "└": ((0, 1), (-1, 0)),
    "┘": ((0, -1), (-1, 0)),
}


class SpiderError(Exception):
    pass


@dataclass(frozen=True)
class Diagnostic:
    row: int
    offset: int
    message: str
    hint: str = ""
    severity: str = "error"

    def __str__(self) -> str:
        return f"line {self.row}, column {self.offset}: {self.message}"

    def render(self, filename: Path, source_lines: list[str]) -> str:
        line = source_lines[self.row - 1]
        index = self.offset - 1
        marked = line[:index] + ">>" + line[index:index + 1] + "<<" + line[index + 1:]
        result = (
            f"{filename}:{self.row}:{self.offset}: {self.severity}: {self.message}\n"
            f"  location: line {self.row}, column {self.offset} (code-point offset, not display cells)\n"
            f"  {self.row} | {marked}"
        )
        if self.hint:
            result += f"\n  hint: {self.hint}"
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


@dataclass(frozen=True)
class Program:
    caffeine: int
    execution_map: ExecutionMap
    source_lines: tuple[str, ...]


def parse_value(value: str) -> str:
    if value.isascii() and value.isdigit():
        if len(value.lstrip("0")) > 34:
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


def parse_instruction(content: str, line_number: int) -> Instruction:
    if content in ("true", "false"):
        return Instruction("label", content)
    if content.strip(" ") in ("true", "false"):
        raise CompileError(f"line {line_number}: exit labels cannot contain padding spaces")
    content = content.strip(" ")
    if content in ("start", "end"):
        return Instruction(content)
    if assignment := ASSIGN.fullmatch(content):
        expression = assignment.group(2)
        for value in expression.split("+"):
            parse_value(value.strip(" "))
        return Instruction("assign", expression, assignment.group(1))
    if branch := CONDITIONAL.fullmatch(content):
        kind, condition = branch.groups()
        if condition not in ("true", "false"):
            comparison = COMPARISON.fullmatch(condition)
            if comparison is None:
                raise CompileError(f"line {line_number}: unsupported {kind} condition")
            parse_value(comparison.group(1))
            parse_value(comparison.group(3))
        return Instruction(kind, condition)
    if output := CHIRP.fullmatch(content):
        return Instruction("chirp", parse_value(output.group(1)))
    if output_string := CHIRP_STRING.fullmatch(content):
        return Instruction("chirp_string", parse_string(output_string.group(1)))
    raise CompileError(f"line {line_number}: unsupported or invalid box [{content}]")


def parse_map(lines: list[tuple[int, str]]) -> ExecutionMap:
    boxes: list[tuple[int, int, int, Instruction]] = []
    rows = dict(lines)
    uncertain: dict[int, int] = {}
    arrows: dict[tuple[int, int], str] = {}
    wires: dict[tuple[int, int], str] = {}

    def diagnostic(position: tuple[int, int], message: str, hint: str = "") -> Diagnostic:
        return Diagnostic(position[0], position[1] + 1, message, hint)

    def error(position: tuple[int, int], message: str, hint: str = "") -> CompileError:
        return CompileError((diagnostic(position, message, hint),))

    for row, line in lines:
        if line.lstrip(" ").startswith("//"):
            continue
        column = 0
        while column < len(line):
            char = line[column]
            if char == " ":
                column += 1
                continue
            if char == "[":
                match = BOX.match(line, column)
                if match is None:
                    raise error(
                        (row, column), "expected an instruction box",
                        "Check matching brackets and string quotes.",
                    )
                try:
                    instruction = parse_instruction(match.group(1), row)
                except CompileError as cause:
                    raise error(
                        (row, column), str(cause).removeprefix(f"line {row}: "),
                        "Check the box syntax and the prototype's supported instructions.",
                    ) from cause
                boxes.append((row, column, match.end(), instruction))
                for offset in range(column, match.end()):
                    if not line[offset].isascii():
                        uncertain.setdefault(row, offset)
                        break
                column = match.end()
                continue
            if char in ARROWS:
                arrows[row, column] = char
            elif char in WIRE_PORTS:
                wires[row, column] = char
            elif line.startswith("//", column):
                raise error(
                    (row, column), "comments must be on their own line",
                    "Move // and its text to a separate line; comment lines cannot bridge path gaps.",
                )
            else:
                raise error(
                    (row, column), f"unsupported map character {char!r}",
                    "Use instruction boxes, arrows, or supported wire characters; text is not skipped.",
                )
            column += 1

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
            row, column = position
            line = rows[row]
            while 0 <= column < len(line) and line[column] == " ":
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
        if instruction.kind in ("while", "if", "label"):
            check_column((row, left))

    def claim_contact(index: int, position: tuple[int, int]) -> None:
        contact = (index, position)
        if contact in contacts:
            row, left, _, _ = boxes[index]
            raise error(
                (row, left), "paths share a box connection cell",
                f"Separate the paths at line {position[0]}, code-point offset {position[1] + 1}.",
            )
        contacts.add(contact)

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
        if boxes[target][3].kind == "label":
            raise error(arrow_position, "arrows must point into executable boxes")
        claim_contact(target, step(target_position, reverse))
        position = adjacent(arrow_position, reverse)
        source = box_at(position)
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
                        f"Tracing backward stops at line {stop_row}, code-point offset {stop_column + 1}."
                        if stop_row in rows and 0 <= stop_column <= len(rows[stop_row])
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
            if owner is None or boxes[owner][3].kind not in ("while", "if"):
                raise error((row, left), "exit label must belong to a while or if box")
            source = owner
            sides = exit_sides.setdefault(source, set())
            if reverse in sides:
                raise error((row, left), f"{boxes[source][3].kind} exits must use different sides")
            sides.add(reverse)
        elif boxes[source][3].kind in ("while", "if"):
            row, left, _, _ = boxes[source]
            raise error((row, left), f"{boxes[source][3].kind} exit requires a true or false label")
        claim_contact(source, step(position, (-reverse[0], -reverse[1])))
        outgoing[source].append(Edge(target, label))
        incoming[target].append(source)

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
    starts = [index for index, box in enumerate(boxes) if box[3].kind == "start"]
    ends = [index for index, box in enumerate(boxes) if box[3].kind == "end"]
    if len(starts) != 1 or not ends:
        positions = [(boxes[index][0], boxes[index][1]) for index in starts]
        if not positions:
            row, line = lines[0]
            positions = [(row, len(line) - len(line.lstrip(" ")))]
        raise CompileError(tuple(
            diagnostic(position, "map requires exactly one [start] and at least one [end]")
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
            box[0], box[1] + 1, "unreachable box: no path from [start]",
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
        if instruction.kind in ("while", "if"):
            labels = [edge.label for edge in outgoing[index]]
            problems = [
                f"{label} exit {'missing' if labels.count(label) == 0 else 'duplicated'}"
                for label in ("true", "false") if labels.count(label) != 1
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
        expected_in = 0 if instruction.kind == "start" else 1
        expected_out = 0 if instruction.kind == "end" else 1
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
        tuple((box[0], box[1] + 1) for box in boxes),
        starts[0],
        tuple(box[2] for box in boxes),
        warnings,
    )


def compile_source(source: str) -> Program:
    source = source.replace("\r\n", "\n")
    for character in source:
        codepoint = ord(character)
        if (codepoint < 32 and character != "\n") or 127 <= codepoint <= 159:
            raise CompileError(f"unsupported control character U+{codepoint:04X}")
        if codepoint in (0x2028, 0x2029, 0xFEFF):
            raise CompileError(f"prohibited character U+{codepoint:04X}")
    lines = source.split("\n")
    if not lines:
        raise CompileError("missing caffeine declaration")
    declaration = CONFIG.fullmatch(lines[0])
    if declaration is None:
        raise CompileError("line 1: expected [☕ = integer] declaration")
    caffeine_text = declaration.group(1).lstrip("0") or "0"
    if len(caffeine_text) > 5 or int(caffeine_text) > 10000:
        raise CompileError("line 1: caffeine must be between 0 and 10000")
    caffeine = int(caffeine_text)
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
    return Program(caffeine, parse_map(map_lines), tuple(lines))


def show_spidercam(
    program: Program, current: int, step: int, caffeine: int,
    variables: dict[str, int], observation: TextIO,
) -> None:
    execution_map = program.execution_map
    row, column = execution_map.positions[current]
    status = "finished" if execution_map.instructions[current].kind == "end" else "before"
    frame = [
        f"[SpiderCam step={step} {status} line={row} offset={column} caffeine={caffeine}]",
        "variables: {" + ", ".join(
            f"{name}={Decimal(variables[name]):f}" for name in sorted(variables)
        ) + "}",
    ]
    for number, line in enumerate(program.source_lines, 1):
        if number == row:
            end = execution_map.end_columns[current]
            line = line[:column - 1] + ">>" + line[column - 1:end] + "<<" + line[end:]
        frame.append(f"{number:4} | {line}")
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
    step_input: TextIO | None = None,
) -> int:
    if step_input is not None and observation is None:
        raise ValueError("SpiderCam stepping requires an observation stream")
    variables: dict[str, int] = {}
    caffeine = program.caffeine
    arithmetic = Context(prec=34, rounding=ROUND_HALF_EVEN)

    def value_of(value: str) -> int:
        if value.isascii() and value.isdigit():
            return int(value.lstrip("0") or "0")
        if value not in variables:
            row, column = program.execution_map.positions[current]
            message = f"undefined variable: {value}"
            hint = (
                f"Assign {value} before reading it on this execution path, and check its spelling. "
                "A later or unreachable assignment does not initialize it."
            )
            candidates = get_close_matches(value, sorted(variables), n=3, cutoff=0.8)
            if candidates:
                hint += " Did you mean: " + ", ".join(candidates) + "?"
            raise RuntimeError_(message, diagnostic=Diagnostic(
                row, column, message, hint,
            ))
        return variables[value]

    execution_map = program.execution_map
    current = execution_map.start
    step = 0
    while True:
        instruction = execution_map.instructions[current]
        edges = execution_map.outgoing[current]
        if observation is not None:
            step += 1
            show_spidercam(program, current, step, caffeine, variables, observation)
        if instruction.kind == "end":
            return caffeine
        if step_input is not None and observation is not None:
            wait_for_spidercam(step_input, observation)
        if instruction.kind == "assign":
            values = [value_of(value.strip(" ")) for value in instruction.value.split("+")]
            variables[instruction.name] = (
                values[0] if len(values) == 1
                else int(arithmetic.add(Decimal(values[0]), Decimal(values[1])))
            )
        elif instruction.kind in ("while", "if"):
            if instruction.value in ("true", "false"):
                condition = instruction.value == "true"
            else:
                comparison = COMPARISON.fullmatch(instruction.value)
                if comparison is None:
                    raise RuntimeError_(f"invalid compiled {instruction.kind} condition")
                left = value_of(comparison.group(1))
                right = value_of(comparison.group(3))
                condition = {
                    "<": left < right, "<=": left <= right,
                    ">": left > right, ">=": left >= right,
                    "==": left == right, "!=": left != right,
                }[comparison.group(2)]
            if condition and instruction.kind == "while":
                if caffeine == 0:
                    row, column = execution_map.positions[current]
                    message = "caffeine exhausted before while body"
                    raise RuntimeError_(message, diagnostic=Diagnostic(
                        row, column, message,
                        "Remaining caffeine: 0; this condition is true, but its body has not been entered. "
                        "Review the loop condition and updates, or increase the initial [☕ = integer] "
                        "within 0..10000 if more iterations are intended. All loops share the same supply.",
                    ))
                caffeine -= 1
            label = "true" if condition else "false"
            current = next(edge.target for edge in edges if edge.label == label)
            continue
        elif instruction.kind in ("chirp", "chirp_string"):
            try:
                value = (
                    format(Decimal(value_of(instruction.value)), "f")
                    if instruction.kind == "chirp"
                    else instruction.value
                )
                print(value, file=output, flush=True)
            except (OSError, UnicodeError) as error:
                raise RuntimeError_(
                    f"output failed; some output may already have been written: {error}"
                ) from error
        current = edges[0].target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DrunkSpider prototype: first slice")
    parser.add_argument("command", choices=["run", "check"])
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
    args = parser.parse_args(argv)
    if args.spidercam > 1:
        parser.error("--spidercam may only be specified once")
    if args.spidercam_step > 1:
        parser.error("--spidercam-step may only be specified once")
    if args.strict_unreachable > 1:
        parser.error("--strict-unreachable may only be specified once")
    if args.command == "check" and (args.spidercam or args.spidercam_step):
        parser.error("--spidercam and --spidercam-step are only available with run")
    try:
        data = args.source.read_bytes()
        try:
            source = data.decode("utf-8").removeprefix("\ufeff")
        except UnicodeDecodeError as error:
            raise CompileError(f"invalid UTF-8 at byte {error.start + 1}") from error
        program = compile_source(source)
        for warning in program.execution_map.warnings:
            print(warning.render(args.source, list(program.source_lines)), file=sys.stderr)
        if args.strict_unreachable and program.execution_map.warnings:
            message = (
                "--strict-unreachable rejects unreachable boxes"
                if args.command == "check" else "--strict-unreachable prevents execution"
            )
            print(f"{args.source}: error: {message}", file=sys.stderr)
            return 2
        if args.command == "check":
            return 0
        execute(
            program, sys.stdout,
            observation=sys.stderr if args.spidercam or args.spidercam_step else None,
            step_input=sys.stdin if args.spidercam_step else None,
        )
    except CompileError as error:
        source_lines = source.replace("\r\n", "\n").split("\n") if error.diagnostics or error.warnings else []
        for warning in error.warnings:
            print(warning.render(args.source, source_lines), file=sys.stderr)
        if error.diagnostics:
            for diagnostic in error.diagnostics:
                print(diagnostic.render(args.source, source_lines), file=sys.stderr)
        else:
            print(f"{args.source}: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"{args.source}: {error}", file=sys.stderr)
        return 2
    except RuntimeError_ as error:
        if error.diagnostic is not None:
            print(error.diagnostic.render(args.source, list(program.source_lines)), file=sys.stderr)
        else:
            print(f"{args.source}: {error}", file=sys.stderr)
        return 1
    except ExecutionInterrupted as error:
        print(f"{args.source}: {error}", file=sys.stderr)
        return 130
    except KeyboardInterrupt:
        print(f"{args.source}: interrupted by user", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
