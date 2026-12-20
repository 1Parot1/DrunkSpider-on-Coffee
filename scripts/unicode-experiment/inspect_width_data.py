"""Inspect selected Unicode 18 properties for the display-width experiment.

This is not a width calculator or a source validator.
"""

import argparse
import hashlib
import sys
from pathlib import Path


FILES = {
    "EastAsianWidth-18.0.0.txt": "a0cf29eacd00cfcaec4381c6b7c281685f18dbb4e7ff82b4076ccb342ca839aa",
    "DerivedGeneralCategory-18.0.0.txt": "d6b151d2d40ee9b1876d26f417980f45ffae47b6055ccf7203cb31f07a030f94",
    "PropList-18.0.0.txt": "f438f532e8737bb8a2702126cdf9c4af5e357c58c7acf9d9eb2fc7c1a1d955d6",
    "emoji-data-18.0.0.txt": "80d00f8e616a0ef27fd6b8de3b758c06383b5d917e2977709578e68baf733bf1",
    "emoji-variation-sequences-18.0.0.txt": "ff1707564aa1f1b2fcf4ec92d609d4cb26940bc0d4dcf07f5328ad6879e84da3",
}

POINTS = (0x002D, 0x0041, 0x00A9, 0x0301, 0x0378, 0x2192, 0x6F22,
          0xE000, 0xFDD0, 0x1F577, 0x1F6D9, 0x2FA1E)


def read_verified(directory: Path, filename: str) -> str:
    data = (directory / filename).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FILES[filename]:
        raise ValueError(f"{filename}: unexpected SHA-256 {digest}")
    return data.decode("utf-8")


def parse_range(value: str) -> tuple[int, int]:
    parts = value.split("..")
    if len(parts) not in (1, 2):
        raise ValueError(f"invalid code point range: {value!r}")
    try:
        start = int(parts[0], 16)
        end = int(parts[-1], 16)
    except ValueError as error:
        raise ValueError(f"invalid code point range: {value!r}") from error
    if not 0 <= start <= end <= 0x10FFFF:
        raise ValueError(f"invalid code point range: {value!r}")
    return start, end


def parse_properties(text: str) -> list[tuple[int, int, str]]:
    records = []
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 2 or not fields[1]:
            raise ValueError(f"invalid property record: {line!r}")
        start, end = parse_range(fields[0])
        records.append((start, end, fields[1]))
    if not records:
        raise ValueError("empty property data")
    return records


def property_at(records: list[tuple[int, int, str]], code: int, default: str | None = None) -> str:
    matches = [value for start, end, value in records if start <= code <= end]
    if len(matches) > 1:
        raise ValueError(f"overlapping properties at U+{code:04X}")
    if matches:
        return matches[0]
    if default is None:
        raise ValueError(f"missing property for U+{code:04X}")
    return default


def has_property(records: list[tuple[int, int, str]], code: int, name: str) -> bool:
    matches = sum(start <= code <= end and value == name for start, end, value in records)
    if matches > 1:
        raise ValueError(f"duplicate {name} property at U+{code:04X}")
    return matches == 1


def parse_variations(text: str) -> set[tuple[int, int]]:
    sequences = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or fields[2] or fields[1] not in ("text style", "emoji style"):
            raise ValueError(f"invalid variation record: {line!r}")
        values = fields[0].split()
        if len(values) != 2:
            raise ValueError(f"invalid variation sequence: {line!r}")
        sequence = tuple(int(value, 16) for value in values)
        if not 0 <= sequence[0] <= 0x10FFFF or sequence[1] != (
            0xFE0E if fields[1] == "text style" else 0xFE0F
        ):
            raise ValueError(f"invalid variation sequence: {line!r}")
        if sequence in sequences:
            raise ValueError(f"duplicate variation sequence: {line!r}")
        sequences.add(sequence)
    if not sequences:
        raise ValueError("empty variation data")
    return sequences


def inspect(directory: Path) -> list[tuple[int, str, str, bool, bool, bool, bool]]:
    texts = {name: read_verified(directory, name) for name in FILES}
    east_asian = parse_properties(texts["EastAsianWidth-18.0.0.txt"])
    categories = parse_properties(texts["DerivedGeneralCategory-18.0.0.txt"])
    properties = parse_properties(texts["PropList-18.0.0.txt"])
    emoji = parse_properties(texts["emoji-data-18.0.0.txt"])
    variations = parse_variations(texts["emoji-variation-sequences-18.0.0.txt"])
    if "# @missing: 0000..10FFFF; N" not in texts["EastAsianWidth-18.0.0.txt"].splitlines():
        raise ValueError("unexpected East Asian Width default")
    return [
        (code, property_at(categories, code), property_at(east_asian, code, "N"),
         has_property(properties, code, "Noncharacter_Code_Point"),
         has_property(emoji, code, "Emoji_Presentation"),
         (code, 0xFE0E) in variations, (code, 0xFE0F) in variations)
        for code in POINTS
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_directory", type=Path)
    args = parser.parse_args()
    try:
        rows = inspect(args.data_directory)
        print("code point\tcategory\tEAW\tnoncharacter\temoji presentation\tVS15\tVS16")
        for code, category, width, nonchar, emoji, vs15, vs16 in rows:
            print(f"U+{code:04X}\t{category}\t{width}\t{nonchar}\t{emoji}\t{vs15}\t{vs16}")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"property inspection failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
