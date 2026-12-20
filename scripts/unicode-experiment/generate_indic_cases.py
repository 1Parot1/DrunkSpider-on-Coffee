"""Generate independent Indic segmentation expectations for the Unicode 18 experiment."""

import argparse
import hashlib
import itertools
import sys
from pathlib import Path


DATA_SHA256 = "09c928886a178fcafd93c29e4bd59073a058e5a100b716d425cb563ab50f68c9"
CONSONANTS = range(0x0915, 0x093A)
LINKER = 0x094D
ZWNJ = 0x200C


def verify_properties(data: bytes) -> None:
    digest = hashlib.sha256(data).hexdigest()
    if digest != DATA_SHA256:
        raise ValueError(f"unexpected DerivedCoreProperties SHA-256: {digest}")
    required = {**{code: "Consonant" for code in CONSONANTS}, LINKER: "Linker", 0x200D: "Extend"}
    found = {}
    for line in data.decode("utf-8").splitlines():
        fields = [field.strip() for field in line.partition("#")[0].split(";")]
        if len(fields) != 3 or fields[1] != "InCB":
            continue
        bounds = fields[0].split("..")
        start = int(bounds[0], 16)
        end = int(bounds[-1], 16)
        for code in required:
            if start <= code <= end:
                if code in found:
                    raise ValueError(f"duplicate InCB property for U+{code:04X}")
                found[code] = fields[2]
    for code, expected in required.items():
        if found.get(code) != expected:
            raise ValueError(f"U+{code:04X}: expected InCB={expected}, got {found.get(code)!r}")


def generate_cases():
    for first, second in itertools.product(CONSONANTS, repeat=2):
        yield f"÷ {first:04X} × {LINKER:04X} × {second:04X} ÷"
    for first, second, third in itertools.product(CONSONANTS, repeat=3):
        yield f"÷ {first:04X} × {LINKER:04X} × {second:04X} × {LINKER:04X} × {third:04X} ÷"
    for first, second in itertools.product(CONSONANTS, repeat=2):
        yield f"÷ {first:04X} × {LINKER:04X} × {ZWNJ:04X} ÷ {second:04X} ÷"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("derived_core_properties", type=Path)
    args = parser.parse_args()
    try:
        verify_properties(args.derived_core_properties.read_bytes())
        print("# Generated Indic cases: Unicode 18.0.0; expectations are code point boundaries.")
        for case in generate_cases():
            print(case)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"Indic case generation failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
