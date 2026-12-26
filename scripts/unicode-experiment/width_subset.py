"""Experimental width calculation for a deliberately limited subset of clusters.

Not a source validator, production implementation, or complete width algorithm.
"""

import hashlib
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import grapheme

from generate_indic_cases import verify_properties
from inspect_width_data import (
    has_property, parse_properties, parse_range, parse_variations, property_at, read_verified,
)


EMOJI_SEQUENCES_SHA256 = "1823dce71f3dd9cb0ad1976797baee4ffbdc1909756f43af8ce4c57f732843a4"
EMOJI_ZWJ_SHA256 = "f61b5213bdf85a57741a9f903cb38d0f39a3d13be6ff4aca3b39857e859a9191"
VS15, VS16 = 0xFE0E, 0xFE0F


class ClusterWidthError(ValueError):
    """A width error that can retain the grapheme cluster that caused it."""

    def __init__(self, message: str, cluster: str | None = None):
        super().__init__(message)
        self.cluster = cluster
        self.reason = message


class UnknownWidth(ClusterWidthError):
    """The example has no determined width under the experimental rules."""


class UnsupportedCluster(ClusterWidthError):
    """The example is outside this experiment's supported subset."""


def basic_emoji_singles(text: str) -> list[tuple[int, int, str]]:
    result = []
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or not all(fields):
            raise ValueError(f"invalid emoji sequence record: {line!r}")
        if fields[1] == "Basic_Emoji" and len(fields[0].split()) == 1:
            start, end = parse_range(fields[0])
            result.append((start, end, "Basic_Emoji"))
    if not result:
        raise ValueError("no Basic_Emoji singleton data")
    return result


def rgi_flags(text: str) -> set[tuple[int, int]]:
    result = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or not all(fields):
            raise ValueError(f"invalid emoji sequence record: {line!r}")
        if fields[1] != "RGI_Emoji_Flag_Sequence":
            continue
        values = fields[0].split()
        if len(values) != 2 or any(
                not value or any(ch not in "0123456789ABCDEFabcdef" for ch in value)
                for value in values):
            raise ValueError(f"invalid RGI flag sequence: {line!r}")
        flag = (int(values[0], 16), int(values[1], 16))
        if any(not 0x1F1E6 <= code <= 0x1F1FF for code in flag) or flag in result:
            raise ValueError(f"invalid or duplicate RGI flag sequence: {line!r}")
        result.add(flag)
    if not result:
        raise ValueError("no RGI flag sequence data")
    return result


def rgi_tags(text: str) -> set[tuple[int, ...]]:
    result = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or not all(fields):
            raise ValueError(f"invalid emoji sequence record: {line!r}")
        if fields[1] != "RGI_Emoji_Tag_Sequence":
            continue
        values = fields[0].split()
        if any(any(ch not in "0123456789ABCDEFabcdef" for ch in value) for value in values):
            raise ValueError(f"invalid RGI tag sequence: {line!r}")
        points = tuple(int(value, 16) for value in values)
        if (len(points) < 3 or points[0] != 0x1F3F4 or points[-1] != 0xE007F
                or any(not (0xE0030 <= code <= 0xE0039 or 0xE0061 <= code <= 0xE007A)
                       for code in points[1:-1]) or points in result):
            raise ValueError(f"invalid or duplicate RGI tag sequence: {line!r}")
        result.add(points)
    if not result:
        raise ValueError("no RGI tag sequence data")
    return result


def rgi_modifiers(text: str, emoji: list[tuple[int, int, str]]) -> set[tuple[int, int]]:
    result = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or not all(fields):
            raise ValueError(f"invalid emoji sequence record: {line!r}")
        if fields[1] != "RGI_Emoji_Modifier_Sequence":
            continue
        values = fields[0].split()
        if len(values) != 2 or any(
                not value or any(ch not in "0123456789ABCDEFabcdef" for ch in value)
                for value in values):
            raise ValueError(f"invalid modifier sequence: {line!r}")
        base, modifier = (int(value, 16) for value in values)
        if (base > 0x10FFFF or 0xD800 <= base <= 0xDFFF
                or not has_property(emoji, base, "Emoji_Modifier_Base")
                or not has_property(emoji, modifier, "Emoji_Modifier")
                or (base, modifier) in result):
            raise ValueError(f"invalid or duplicate modifier sequence: {line!r}")
        result.add((base, modifier))
    if not result:
        raise ValueError("no RGI modifier sequence data")
    return result


def emoji_keycaps(text: str) -> set[tuple[int, int, int]]:
    result = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or not all(fields):
            raise ValueError(f"invalid emoji sequence record: {line!r}")
        if fields[1] != "Emoji_Keycap_Sequence":
            continue
        values = fields[0].split()
        if len(values) != 3 or any(
                not value or any(ch not in "0123456789ABCDEFabcdef" for ch in value)
                for value in values):
            raise ValueError(f"invalid keycap sequence: {line!r}")
        sequence = (int(values[0], 16), int(values[1], 16), int(values[2], 16))
        if (sequence[0] not in (0x23, 0x2A, *range(0x30, 0x3A))
                or sequence[1:] != (VS16, 0x20E3) or sequence in result):
            raise ValueError(f"invalid or duplicate keycap sequence: {line!r}")
        result.add(sequence)
    if not result:
        raise ValueError("no emoji keycap sequence data")
    return result


def rgi_zwj_sequences(text: str) -> set[tuple[int, ...]]:
    result = set()
    for line in text.splitlines():
        content = line.partition("#")[0].strip()
        if not content:
            continue
        fields = [part.strip() for part in content.split(";")]
        if len(fields) != 3 or fields[1] != "RGI_Emoji_ZWJ_Sequence" or not fields[2]:
            raise ValueError(f"invalid emoji ZWJ record: {line!r}")
        values = fields[0].split()
        if any(not value or any(ch not in "0123456789ABCDEFabcdef" for ch in value) for value in values):
            raise ValueError(f"invalid emoji ZWJ sequence: {line!r}")
        points = tuple(int(value, 16) for value in values)
        if (len(points) < 3 or 0x200D not in points or
                any(code > 0x10FFFF or 0xD800 <= code <= 0xDFFF for code in points)
                or points in result):
            raise ValueError(f"invalid or duplicate emoji ZWJ sequence: {line!r}")
        result.add(points)
    if not result:
        raise ValueError("empty emoji ZWJ sequence data")
    return result


def indic_conjunct(points: list[int]) -> bool:
    if not points or not 0x0915 <= points[0] <= 0x0939:
        return False
    index = 1
    joins = 0
    while index < len(points):
        if points[index] != 0x094D:
            return False
        index += 1
        if index < len(points) and points[index] == 0x200D:
            index += 1
        if index >= len(points) or not 0x0915 <= points[index] <= 0x0939:
            return False
        index += 1
        joins += 1
    return joins > 0


def indic_nukta_conjunct(points: list[int]) -> bool:
    return (
        len(points) == 4
        and 0x0915 <= points[0] <= 0x0939
        and points[1:3] == [0x093C, 0x094D]
        and 0x0915 <= points[3] <= 0x0939
    )


NUKTA_CONSONANT_DECOMPOSITIONS = {
    0x0958: 0x0915,
    0x0959: 0x0916,
    0x095A: 0x0917,
    0x095B: 0x091C,
    0x095C: 0x0921,
    0x095D: 0x0922,
    0x095E: 0x092B,
    0x095F: 0x092F,
}


def _nukta_consonant_end(points: list[int], index: int) -> int | None:
    if index >= len(points):
        return None
    code = points[index]
    if code in NUKTA_CONSONANT_DECOMPOSITIONS:
        return index + 1
    if (code in NUKTA_CONSONANT_DECOMPOSITIONS.values()
            and index + 1 < len(points) and points[index + 1] == 0x093C):
        return index + 2
    return None


def indic_precomposed_nukta_conjunct(points: list[int]) -> bool:
    return (
        len(points) == 3
        and points[0] in NUKTA_CONSONANT_DECOMPOSITIONS
        and points[1] == 0x094D
        and 0x0915 <= points[2] <= 0x0939
    )


def indic_canonical_nukta_conjunct(points: list[int]) -> bool:
    left_end = _nukta_consonant_end(points, 0)
    if left_end is None or left_end >= len(points) or points[left_end] != 0x094D:
        return False
    right_end = _nukta_consonant_end(points, left_end + 1)
    return right_end == len(points)


def indic_trailing_nukta_conjunct(points: list[int]) -> bool:
    if len(points) < 3 or not 0x0915 <= points[0] <= 0x0939 or points[1] != 0x094D:
        return False
    right_end = _nukta_consonant_end(points, 2)
    return right_end == len(points)


@dataclass(frozen=True)
class WidthData:
    categories: list[tuple[int, int, str]]
    east_asian: list[tuple[int, int, str]]
    properties: list[tuple[int, int, str]]
    emoji: list[tuple[int, int, str]]
    variations: set[tuple[int, int]]
    basic_emoji: list[tuple[int, int, str]]
    flags: set[tuple[int, int]]
    keycaps: set[tuple[int, int, int]]
    modifiers: set[tuple[int, int]]
    tags: set[tuple[int, ...]]
    rgi_zwj: set[tuple[int, ...]]

    @classmethod
    def load(cls, directory: Path) -> "WidthData":
        if version("graphemeu") != "0.11.0":
            raise ValueError("expected graphemeu 0.11.0")
        verify_properties((directory / "DerivedCoreProperties-18.0.0.txt").read_bytes())
        categories = parse_properties(read_verified(directory, "DerivedGeneralCategory-18.0.0.txt"))
        east_text = read_verified(directory, "EastAsianWidth-18.0.0.txt")
        if "# @missing: 0000..10FFFF; N" not in east_text.splitlines():
            raise ValueError("unexpected East Asian Width default")
        properties = parse_properties(read_verified(directory, "PropList-18.0.0.txt"))
        emoji = parse_properties(read_verified(directory, "emoji-data-18.0.0.txt"))
        variations = parse_variations(read_verified(directory, "emoji-variation-sequences-18.0.0.txt"))
        data = (directory / "emoji-sequences-18.0.0.txt").read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != EMOJI_SEQUENCES_SHA256:
            raise ValueError(f"emoji-sequences-18.0.0.txt: unexpected SHA-256 {digest}")
        zwj_data = (directory / "emoji-zwj-sequences-18.0.0.txt").read_bytes()
        digest = hashlib.sha256(zwj_data).hexdigest()
        if digest != EMOJI_ZWJ_SHA256:
            raise ValueError(f"emoji-zwj-sequences-18.0.0.txt: unexpected SHA-256 {digest}")
        sequence_text = data.decode("utf-8")
        return cls(categories, parse_properties(east_text), properties, emoji,
                   variations, basic_emoji_singles(sequence_text), rgi_flags(sequence_text),
                   emoji_keycaps(sequence_text), rgi_modifiers(sequence_text, emoji),
                   rgi_tags(sequence_text),
                   rgi_zwj_sequences(zwj_data.decode("utf-8")))

    def width(self, cluster: str) -> int:
        if not cluster or list(grapheme.graphemes(cluster)) != [cluster]:
            raise UnsupportedCluster("expected exactly one nonempty grapheme cluster")
        points = [ord(ch) for ch in cluster]
        if tuple(points) in self.rgi_zwj or tuple(points) in self.tags:
            return 2
        if len(points) == 3 and (points[0], points[1], points[2]) in self.keycaps:
            return 2
        if len(points) == 2 and (points[0], points[1]) in self.modifiers:
            return 2
        if indic_conjunct(points):
            return 2
        if indic_nukta_conjunct(points):
            return 2
        if indic_precomposed_nukta_conjunct(points) or indic_canonical_nukta_conjunct(points):
            return 2
        if indic_trailing_nukta_conjunct(points):
            return 2
        if (len(points) == 3 and 0x0915 <= points[0] <= 0x0939
                and points[1:] == [0x094D, 0x200C]):
            return 1
        category_reasons = []
        unassigned_codes = set()
        for code in points:
            if has_property(self.properties, code, "Noncharacter_Code_Point"):
                category_reasons.append(f"noncharacter U+{code:04X}")
                continue
            category = property_at(self.categories, code)
            if category == "Cn":
                category_reasons.append(f"unassigned code point U+{code:04X}")
                unassigned_codes.add(code)
            elif category == "Co":
                category_reasons.append(f"private-use code point U+{code:04X}")
        if category_reasons:
            reasons = list(category_reasons)
            for base, selector in zip(points, points[1:]):
                if (base in unassigned_codes and selector in (VS15, VS16)
                        and (base, selector) not in self.variations):
                    reasons.append(
                        f"undefined variation U+{base:04X} U+{selector:04X}"
                    )
            raise UnknownWidth("; ".join(reasons))
        end = len(points)
        while end > 0:
            code = points[end - 1]
            if (has_property(self.properties, code, "Variation_Selector")
                    or property_at(self.categories, code) not in ("Mn", "Mc", "Me")):
                break
            end -= 1
            prefix = tuple(points[:end])
            if (prefix in self.rgi_zwj or prefix in self.tags
                    or (len(prefix) == 2 and (prefix[0], prefix[1]) in self.modifiers)):
                return 2
        base = points[0]
        if 0x1F1E6 <= base <= 0x1F1FF:
            pair = len(points) > 1 and 0x1F1E6 <= points[1] <= 0x1F1FF
            suffix = points[2 if pair else 1:]
            if len(suffix) == 1 and suffix[0] in (VS15, VS16):
                last_indicator = points[1] if pair else base
                if (last_indicator, suffix[0]) not in self.variations:
                    reasons = []
                    if pair and (base, points[1]) not in self.flags:
                        reasons.append("non-RGI flag")
                    elif not pair:
                        reasons.append("single regional indicator")
                    reasons.append(
                        f"undefined variation U+{last_indicator:04X} U+{suffix[0]:04X}"
                    )
                    raise UnknownWidth("; ".join(reasons))
                raise UnsupportedCluster("defined regional indicator variation not supported")
            if any(has_property(self.properties, code, "Variation_Selector")
                   or property_at(self.categories, code) not in ("Mn", "Mc", "Me")
                   for code in suffix):
                raise UnsupportedCluster("unsupported regional indicator suffix")
            if pair:
                if (base, points[1]) in self.flags:
                    return 2
                raise UnknownWidth("non-RGI flag")
            raise UnknownWidth("single regional indicator")
        category = property_at(self.categories, base)
        if category[0] not in "LNPSZ" or has_property(self.emoji, base, "Emoji_Modifier"):
            raise UnsupportedCluster("no supported initial base")

        selector = None
        for index, code in enumerate(points[1:], 1):
            if code in (VS15, VS16):
                if index != 1 or selector is not None:
                    raise UnsupportedCluster("variation selector outside supported position")
                if (base, code) not in self.variations:
                    raise UnknownWidth(f"undefined variation U+{base:04X} U+{code:04X}")
                selector = code
            elif (has_property(self.properties, code, "Variation_Selector")
                  or has_property(self.emoji, code, "Emoji_Modifier")
                  or property_at(self.categories, code) not in ("Mn", "Mc", "Me")):
                raise UnsupportedCluster(f"unsupported member U+{code:04X}")

        if selector == VS16:
            return 2
        if selector != VS15 and has_property(self.basic_emoji, base, "Basic_Emoji"):
            return 2
        width = property_at(self.east_asian, base, "N")
        if width not in ("N", "Na", "H", "A", "W", "F"):
            raise ValueError(f"unexpected East Asian Width: {width}")
        return 2 if width in ("W", "F") else 1

    def display_segments(self, text: str) -> tuple[tuple[int, int, int], ...]:
        segments = []
        offset = 0
        for cluster in grapheme.graphemes(text):
            end = offset + len(cluster)
            try:
                width = self.width(cluster)
            except ClusterWidthError as cause:
                cause.cluster = cluster
                raise
            except ValueError as cause:
                raise ClusterWidthError(str(cause), cluster) from cause
            segments.append((offset, end, width))
            offset = end
        return tuple(segments)

    def display_width(self, text: str) -> int:
        return sum(width for _, _, width in self.display_segments(text))
