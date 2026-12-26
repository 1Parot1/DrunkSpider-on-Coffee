import os
import itertools
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import grapheme

from inspect_width_data import has_property, property_at
from width_subset import UnknownWidth, UnsupportedCluster, WidthData


CASES = (
    ("A", "1"), ("A\u0301", "1"), ("A\u0301\u0308", "1"),
    ("漢", "2"), ("漢\u0301", "2"), ("→", "1"),
    ("\u0915", "1"), ("\u0966", "1"), ("\u060c", "1"), ("\u00a0", "1"),
    ("\u094d", "unsupported"), ("\u200b", "unsupported"),
    ("©", "1"), ("©\ufe0e", "1"), ("©\ufe0f", "2"),
    ("🕷", "1"), ("🕷\ufe0e", "1"), ("🕷\ufe0f", "2"),
    ("🕷\ufe0f\u0301", "2"), ("☕", "2"), ("☕\ufe0e", "2"),
    ("☕\ufe0f", "2"), ("🛙", "2"),
    ("\u0378", "unknown"), ("\ue000", "unknown"), ("\ufdd0", "unknown"),
    ("\U0002fa1e", "unknown"), ("-\ufe0e", "unknown"), ("-\ufe0f", "unknown"),
    ("", "unsupported"), ("AB", "unsupported"), ("\u0301", "unsupported"),
    ("👍🏽", "2"), ("☝🏿", "2"), ("A🏽", "unsupported"), ("🏽", "unsupported"),
    ("👍🏽\u0308", "2"), ("👍🏽🏽", "unsupported"), ("👩\u200d💻", "2"),
    ("👍🏽\ufe0f", "unsupported"), ("👍🏽\u0308\ufe0f", "unsupported"),
    ("👍🏽\ufe0f\u0308", "unsupported"), ("👩\u200d💻\u180b", "unsupported"),
    ("👩\u200d💻\U000e0100", "unsupported"),
    ("\U0001f3f4", "2"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f", "2"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067", "unsupported"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e007a\U000e007f", "unsupported"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f\u0308", "2"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f\ufe0e", "unsupported"),
    ("\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f\ufe0f\u0308", "unsupported"),
    ("👩\u200d🕷", "unsupported"), ("👩\u200d🕷\u0308", "unsupported"), ("👩\u200d💻\u0301", "2"),
    ("👩\u200d💻\ufe0e", "unsupported"), ("👩\u200d💻\ufe0f", "unsupported"),
    ("🇯🇵", "2"), ("🇦", "unknown"), ("🇦🇦", "unknown"),
    ("🇦\u0308", "unknown"), ("🇦🇦\u0308", "unknown"),
    ("🇯🇵\u0308", "2"), ("🇯🇵\u093e\u20dd", "2"),
    ("🇯🇵\ufe0e", "unknown"), ("🇯🇵\ufe0f", "unknown"),
    ("🇯🇵\u180b", "unsupported"), ("🇯🇵\ufe00", "unsupported"),
    ("🇯🇵\U000e0100", "unsupported"), ("🇯🇵\u0308\ufe0f", "unsupported"),
    ("🇦\ufe0e", "unknown"), ("🇦\ufe0f", "unknown"),
    ("🇦🇦\ufe0e", "unknown"), ("🇦🇦\ufe0f", "unknown"),
    ("🇯🇵\ufe0f\u0308", "unsupported"), ("🇯🇵\ufe0f\ufe0f", "unsupported"),
    ("🇯🇵\u200d", "unsupported"), ("🇯🇵\U0001f3fd", "unsupported"),
    ("1\ufe0f\u20e3", "2"), ("#\ufe0f\u20e3", "2"),
    ("1\u20e3", "1"), ("1\ufe0e\u20e3", "1"),
    ("1\ufe0f\u20e3\u0308", "2"), ("A\ufe0f\u20e3", "unknown"),
    ("1\u20e3\ufe0f", "unsupported"), ("1\ufe0f\ufe0f\u20e3", "unsupported"),
    ("A\u180b", "unsupported"), ("A\u180f", "unsupported"),
    ("©\ufe0f\u180b", "unsupported"), ("1\ufe0f\u20e3\u180b", "unsupported"),
    ("\u0915\u093e", "1"), ("\u0915\u093f", "1"),
    ("क्\u0924", "2"), ("\u0915\u093c\u094d\u0924", "2"),
    ("\u0958\u094d\u0924", "2"),
    ("\u0915\u094d\u0958", "2"), ("\u0915\u094d\u0915\u093c", "2"),
    ("क्\u0958", "2"), ("A\ufe00", "unsupported"),
    ("A\U000e0100", "unsupported"), ("A\u0301\ufe0f", "unsupported"),
) + tuple(
    (text, "unsupported")
    for indicator in ("🇦", "🇦🇦", "🇯🇵")
    for mark in ("\u0308", "\u093e", "\u20dd")
    for selector in ("\ufe0e", "\ufe0f")
    for text in (indicator + mark + selector, indicator + selector + mark)
)

NUKTA_CANONICAL_MAPPINGS = (
    (0x0958, 0x0915), (0x0959, 0x0916), (0x095A, 0x0917), (0x095B, 0x091C),
    (0x095C, 0x0921), (0x095D, 0x0922), (0x095E, 0x092B), (0x095F, 0x092F),
)


@unittest.skipUnless(os.environ.get("DS_UNICODE_DATA") and os.environ.get("DS_RUST_WIDTH_DRIVER"),
                     "official data directory and Rust width driver not supplied")
class CrossLanguageWidthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = Path(os.environ["DS_UNICODE_DATA"])
        cls.driver = str(Path(os.environ["DS_RUST_WIDTH_DRIVER"]).resolve())
        cls.data = WidthData.load(cls.directory)

    def run_driver(self, data, directory=None):
        return subprocess.run(
            [self.driver, str(directory or self.directory)], input=data,
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )

    def test_independent_expectations_and_parity(self):
        input_data = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text, _ in CASES)
        result = self.run_driver(input_data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(result.stdout.splitlines()), len(CASES))
        for (text, expected), rust_result in zip(CASES, result.stdout.splitlines()):
            with self.subTest(text=text):
                try:
                    python_result = str(self.data.width(text))
                except UnknownWidth:
                    python_result = "unknown"
                except UnsupportedCluster:
                    python_result = "unsupported"
                self.assertEqual(python_result, expected)
                self.assertEqual(rust_result, expected)

    def test_east_asian_neutral_examples_keep_category_specific_outcomes(self):
        examples = (
            (0x0915, "Lo", "1"),
            (0x0966, "Nd", "1"),
            (0x060C, "Po", "1"),
            (0x00A9, "So", "1"),
            (0x00A0, "Zs", "1"),
            (0x094D, "Mn", "unsupported"),
            (0x200B, "Cf", "unsupported"),
            (0x0378, "Cn", "unknown"),
        )
        for code, category, expected in examples:
            with self.subTest(code=f"U+{code:04X}"):
                self.assertEqual(property_at(self.data.categories, code), category)
                self.assertEqual(property_at(self.data.east_asian, code, "N"), "N")
                try:
                    actual = str(self.data.width(chr(code)))
                except UnknownWidth:
                    actual = "unknown"
                except UnsupportedCluster:
                    actual = "unsupported"
                self.assertEqual(actual, expected)

    def test_noncharacters_private_use_and_unassigned_with_marks(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        noncharacters = set(range(0xFDD0, 0xFDF0)) | {
            (plane << 16) + end for plane in range(17) for end in (0xFFFE, 0xFFFF)
        }
        official_noncharacters = {
            code for start, end, name in self.data.properties
            if name == "Noncharacter_Code_Point" for code in range(start, end + 1)
        }
        self.assertEqual(noncharacters, official_noncharacters)
        self.assertEqual(len(noncharacters), 66)
        private_use = (0xE000, 0xF8FF, 0xF0000, 0xFFFFD, 0x100000, 0x10FFFD)
        unassigned = (0x0378, 0x2FA1E)
        for code in noncharacters:
            self.assertEqual(property_at(self.data.categories, code), "Cn")
        for code in private_use:
            self.assertEqual(property_at(self.data.categories, code), "Co")
            self.assertEqual(property_at(self.data.east_asian, code, "N"), "A")
            self.assertFalse(has_property(self.data.properties, code, "Noncharacter_Code_Point"))
        for code, width in zip(unassigned, ("N", "W")):
            self.assertEqual(property_at(self.data.categories, code), "Cn")
            self.assertEqual(property_at(self.data.east_asian, code, "N"), width)
            self.assertFalse(has_property(self.data.properties, code, "Noncharacter_Code_Point"))

        codes = sorted(noncharacters) + list(private_use) + list(unassigned)
        self.assertEqual((len(codes), len(set(codes))), (74, 74))
        for code in codes:
            text = chr(code)
            self.assertEqual(list(grapheme.graphemes(text)), [text], f"U+{code:04X}")
            with self.assertRaises(UnknownWidth, msg=f"U+{code:04X}"):
                self.data.width(text)
        corpus = "".join(f"{code:X}\n" for code in codes)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["0,1"] * len(codes))
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(codes))

        suffixes = ("\u0308", "\u093e", "\u20dd", "\u0308\u093e\u20dd")
        for code, category in ((0x0308, "Mn"), (0x093E, "Mc"), (0x20DD, "Me")):
            self.assertEqual(property_at(self.data.categories, code), category)
            self.assertFalse(has_property(self.data.properties, code, "Variation_Selector"))
        texts = [chr(code) + suffix for code in codes for suffix in suffixes]
        self.assertEqual((len(texts), len(set(texts))), (296, 296))
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        unknown_bases = (0xFDD0, 0xE000, 0x2FA1E)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in unknown_bases],
            ["Cn", "Co", "Cn"],
        )
        self.assertTrue(has_property(self.data.properties, 0xFDD0, "Noncharacter_Code_Point"))
        texts = [
            chr(base) + suffix + chr(selector)
            for base in unknown_bases
            for suffix in ("\u0308", "\u093e", "\u20dd")
            for selector in selectors
        ]
        self.assertEqual(len(texts), 2340)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_unknown_bases_with_combining_marks_and_variation_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        noncharacters = set(range(0xFDD0, 0xFDF0)) | {
            (plane << 16) + end for plane in range(17) for end in (0xFFFE, 0xFFFF)
        }
        official_noncharacters = {
            code for start, end, name in self.data.properties
            if name == "Noncharacter_Code_Point" for code in range(start, end + 1)
        }
        self.assertEqual(noncharacters, official_noncharacters)
        private_use = (0xE000, 0xF8FF, 0xF0000, 0xFFFFD, 0x100000, 0x10FFFD)
        unassigned = (0x0378, 0x2FA1E)
        bases = sorted(noncharacters) + list(private_use) + list(unassigned)
        self.assertEqual((len(bases), len(set(bases))), (74, 74))
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 66 + ["Co"] * 6 + ["Cn", "Cn"],
        )
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )
        texts = [
            chr(base) + chr(selector) + chr(mark)
            for base in bases for selector in selectors for mark in marks
        ]
        texts += [
            chr(base) + chr(mark) + chr(selector)
            for base in bases for mark in marks for selector in selectors
        ]
        self.assertEqual((len(texts), len(set(texts))), (115440, 115440))
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=120, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}"] * len(texts))
        result = subprocess.run(
            [self.driver, str(self.directory)], input=corpus, capture_output=True,
            text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_unknown_bases_with_two_interleaved_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        noncharacters = set(range(0xFDD0, 0xFDF0)) | {
            (plane << 16) + end for plane in range(17) for end in (0xFFFE, 0xFFFF)
        }
        official_noncharacters = {
            code for start, end, name in self.data.properties
            if name == "Noncharacter_Code_Point" for code in range(start, end + 1)
        }
        self.assertEqual(noncharacters, official_noncharacters)
        private_use = (0xE000, 0xF8FF, 0xF0000, 0xFFFFD, 0x100000, 0x10FFFD)
        unassigned = (0x0378, 0x2FA1E)
        bases = sorted(noncharacters) + list(private_use) + list(unassigned)
        self.assertEqual((len(bases), len(set(bases))), (74, 74))
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 66 + ["Co"] * 6 + ["Cn", "Cn"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )
        texts = set()
        for base in bases:
            for selector in selectors:
                for first, second in itertools.combinations_with_replacement(marks, 2):
                    for order in set(itertools.permutations((selector, first, second))):
                        texts.add(chr(base) + "".join(map(chr, order)))
        texts = sorted(texts)
        self.assertEqual(len(texts), 519480)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=240, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}"] * len(texts))
        result = subprocess.run(
            [self.driver, str(self.directory)], input=corpus, capture_output=True,
            text=True, encoding="utf-8", timeout=240,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_unknown_boundary_bases_with_three_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )
        texts = set()
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 3):
                    for order in set(itertools.permutations((selector, *selected_marks))):
                        texts.add(chr(base) + "".join(map(chr, order)))
        texts = sorted(texts)
        self.assertEqual(len(texts), 280800)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=180, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}"] * len(texts))
        result = subprocess.run(
            [self.driver, str(self.directory)], input=corpus, capture_output=True,
            text=True, encoding="utf-8", timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_unknown_boundary_bases_with_four_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )
        texts = set()
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 4):
                    for order in set(itertools.permutations((selector, *selected_marks))):
                        texts.add(chr(base) + "".join(map(chr, order)))
        texts = sorted(texts)
        self.assertEqual(len(texts), 1053000)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=600, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = subprocess.run(
            [self.driver, str(self.directory)], input=corpus, capture_output=True,
            text=True, encoding="utf-8", timeout=600,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_unknown_boundary_bases_with_five_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 20000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 5):
                    orders = sorted(set(itertools.permutations((selector, *selected_marks))))
                    for order in orders:
                        texts.append(chr(base) + "".join(map(chr, order)))
                        if len(texts) == batch_size:
                            verify_batch(texts)
                            total += len(texts)
                            texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 3790800)

    def test_unknown_boundary_bases_with_six_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 6):
                    orders = sorted(set(itertools.permutations((selector, *selected_marks))))
                    for order in orders:
                        texts.append(chr(base) + "".join(map(chr, order)))
                        if len(texts) == batch_size:
                            verify_batch(texts)
                            total += len(texts)
                            texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 13267800)

    def test_unknown_boundary_bases_with_seven_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 7):
                    orders = sorted(set(itertools.permutations((selector, *selected_marks))))
                    for order in orders:
                        texts.append(chr(base) + "".join(map(chr, order)))
                        if len(texts) == batch_size:
                            verify_batch(texts)
                            total += len(texts)
                            texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 45489600)

    def test_unknown_boundary_bases_with_eight_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 8):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 4, 8):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 951600)

    def test_unknown_boundary_bases_with_nine_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 9):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 4, 9):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 1216800)

    def test_unknown_boundary_bases_with_ten_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 10):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 5, 10):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 1443000)

    def test_unknown_boundary_bases_with_eleven_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 11):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 5, 11):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 1755000)

    def test_unknown_boundary_bases_with_twelve_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 12):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 6, 12):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 2028000)

    def test_unknown_boundary_bases_with_thirteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 13):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 6, 13):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 2386800)

    def test_unknown_boundary_bases_with_fourteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 14):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 7, 14):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 2706600)

    def test_unknown_boundary_bases_with_fifteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 15):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 7, 15):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 3112200)

    def test_unknown_boundary_bases_with_sixteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 16):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 8, 16):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 3478800)

    def test_unknown_boundary_bases_with_seventeen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 17):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 8, 17):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 3931200)

    def test_unknown_boundary_bases_with_eighteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 18):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 9, 18):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 4344600)

    def test_unknown_boundary_bases_with_nineteen_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 19):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 9, 19):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 4843800)

    def test_unknown_boundary_bases_with_twenty_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 20):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 10, 20):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 5304000)

    def test_unknown_boundary_bases_with_twenty_one_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 21):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 10, 21):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 5850000)

    def test_unknown_boundary_bases_with_twenty_two_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 22):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 11, 22):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 6357000)

    def test_unknown_boundary_bases_with_twenty_three_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 23):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 11, 23):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 6949800)

    def test_unknown_boundary_bases_with_twenty_four_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 24):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 12, 24):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 7503600)

    def test_unknown_boundary_bases_with_twenty_five_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 25):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 12, 25):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 8143200)

    def test_unknown_boundary_bases_with_twenty_six_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 26):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 13, 26):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 8743800)

    def test_unknown_boundary_bases_with_twenty_seven_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 27):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 13, 27):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 9430200)

    def test_unknown_boundary_bases_with_twenty_eight_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 28):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 14, 28):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 10077600)

    def test_unknown_boundary_bases_with_twenty_nine_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 29):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 14, 29):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 10810800)

    def test_unknown_boundary_bases_with_thirty_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 30):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 15, 30):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 11505000)

    def test_unknown_boundary_bases_with_thirty_one_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 31):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 15, 31):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 12285000)

    def test_unknown_boundary_bases_with_thirty_two_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 32):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 16, 32):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 13026000)

    def test_unknown_boundary_bases_with_thirty_three_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 33):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 16, 33):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 13852800)

    def test_unknown_boundary_bases_with_thirty_four_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 34):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 17, 34):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 14640600)

    def test_unknown_boundary_bases_with_thirty_five_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 35):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 17, 35):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 15514200)

    def test_unknown_boundary_bases_with_thirty_six_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 36):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 18, 36):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 16348800)

    def test_unknown_boundary_bases_with_thirty_seven_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 37):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 18, 37):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 17269200)

    def test_unknown_boundary_bases_with_thirty_eight_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 38):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 19, 38):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 18150600)

    def test_unknown_boundary_bases_with_thirty_nine_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 39):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 19, 39):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 19117800)

    def test_unknown_boundary_bases_with_forty_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 40):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 20, 40):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 20046000)

    def test_unknown_boundary_bases_with_forty_one_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 41):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 20, 41):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 21060000)

    def test_unknown_boundary_bases_with_forty_two_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 42):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 21, 42):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 22035000)

    def test_unknown_boundary_bases_with_forty_three_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 43):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 21, 43):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 23095800)

    def test_unknown_boundary_bases_with_forty_four_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 44):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 22, 44):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 24117600)

    def test_unknown_boundary_bases_with_forty_five_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 45):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 22, 45):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 25225200)

    def test_unknown_boundary_bases_with_forty_six_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 46):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 23, 46):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 26293800)

    def test_unknown_boundary_bases_with_forty_seven_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 47):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 23, 47):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 27448200)

    def test_unknown_boundary_bases_with_forty_eight_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 48):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 24, 48):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 28563600)

    def test_unknown_boundary_bases_with_forty_nine_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 49):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 24, 49):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 29764800)

    def test_unknown_boundary_bases_with_fifty_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 50):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 25, 50):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 30927000)

    def test_unknown_boundary_bases_with_fifty_one_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 51):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 25, 51):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 32175000)

    def test_unknown_boundary_bases_with_fifty_two_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 52):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 26, 52):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 33384000)

    def test_unknown_boundary_bases_with_fifty_three_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 53):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 26, 53):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 34678800)

    def test_unknown_boundary_bases_with_fifty_four_marks_and_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        selectors = [
            code
            for start, end, name in self.data.properties
            if name == "Variation_Selector"
            for code in range(start, end + 1)
        ]
        self.assertEqual((len(selectors), len(set(selectors))), (260, 260))
        bases = (0x0378, 0x2FA1E, 0xFDD0, 0xFDEF, 0xFFFE,
                 0x1FFFE, 0xE000, 0xF8FF, 0xF0000, 0x10FFFD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in bases],
            ["Cn"] * 6 + ["Co"] * 4,
        )
        self.assertEqual(
            [property_at(self.data.east_asian, code, "N") for code in bases],
            ["N", "W", "N", "N", "N", "N", "A", "A", "A", "A"],
        )
        marks = (0x0308, 0x093E, 0x20DD)
        self.assertEqual(
            [property_at(self.data.categories, code) for code in marks],
            ["Mn", "Mc", "Me"],
        )

        def verify_batch(texts):
            for text in texts:
                self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
            corpus = "".join(
                " ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts
            )
            result = subprocess.run(
                [driver, "--neo"], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120, check=True,
            )
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(), [f"0,{len(text)}" for text in texts]
            )
            result = subprocess.run(
                [self.driver, str(self.directory)], input=corpus, capture_output=True,
                text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

        batch_size = 50000
        texts = []
        total = 0
        for base in bases:
            for selector in selectors:
                for selected_marks in itertools.combinations_with_replacement(marks, 54):
                    mark_orders = {
                        selected_marks,
                        selected_marks[::-1],
                        selected_marks[::2] + selected_marks[1::2],
                    }
                    for mark_order in mark_orders:
                        for selector_position in (0, 27, 54):
                            order = list(mark_order)
                            order.insert(selector_position, selector)
                            texts.append(chr(base) + "".join(map(chr, order)))
                            if len(texts) == batch_size:
                                verify_batch(texts)
                                total += len(texts)
                                texts.clear()
        if texts:
            verify_batch(texts)
            total += len(texts)
        self.assertEqual(total, 35934600)

    def test_other_variation_selectors_are_not_combining_marks(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        selectors = (*range(0x180B, 0x180E), 0x180F, *range(0xFE00, 0xFE0E),
                     *range(0xE0100, 0xE01F0))
        self.assertEqual(len(selectors), 258)
        for code in selectors:
            self.assertTrue(has_property(self.data.properties, code, "Variation_Selector"))
        texts = [base + chr(code) for base in ("A", "©\ufe0f", "1\ufe0f\u20e3")
                 for code in selectors]
        self.assertEqual(len(texts), 774)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnsupportedCluster, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unsupported"] * len(texts))

    def test_official_emoji_variations_and_combining_marks(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        variation_text = (self.directory / "emoji-variation-sequences-18.0.0.txt").read_text(
            encoding="utf-8")
        sequences = []
        for line in variation_text.splitlines():
            content = line.partition("#")[0].strip()
            if content:
                sequence, style, trailing = (field.strip() for field in content.split(";"))
                base, selector = (int(code, 16) for code in sequence.split())
                self.assertEqual(trailing, "")
                self.assertEqual(style, {0xFE0E: "text style", 0xFE0F: "emoji style"}[selector])
                sequences.append((base, selector))
        self.assertEqual((len(sequences), len(set(sequences))), (742, 742))
        bases = {base for base, selector in sequences if selector == 0xFE0E}
        self.assertEqual(len(bases), 371)
        self.assertEqual({base for base, selector in sequences if selector == 0xFE0F}, bases)

        east_text = (self.directory / "EastAsianWidth-18.0.0.txt").read_text(encoding="utf-8")
        self.assertIn("# @missing: 0000..10FFFF; N", east_text.splitlines())
        widths = {base: "N" for base in bases}
        seen = set()
        for line in east_text.splitlines():
            content = line.partition("#")[0].strip()
            if content:
                interval, value = (field.strip() for field in content.split(";"))
                ends = [int(code, 16) for code in interval.split("..")]
                for base in bases:
                    if ends[0] <= base <= ends[-1]:
                        self.assertNotIn(base, seen)
                        seen.add(base)
                        widths[base] = value
        self.assertTrue(set(widths.values()) <= {"N", "Na", "H", "A", "W", "F"})
        self.assertEqual((widths[ord("©")], widths[ord("☕")]), ("N", "W"))
        suffixes = ("", "\u0308", "\u093e", "\u20dd")
        for code, category in ((0x0308, "Mn"), (0x093E, "Mc"), (0x20DD, "Me")):
            self.assertEqual(property_at(self.data.categories, code), category)
        texts = [chr(base) + chr(selector) + suffix
                 for base, selector in sequences for suffix in suffixes]
        expected = ["2" if selector == 0xFE0F or widths[base] in ("W", "F") else "1"
                    for base, selector in sequences for _ in suffixes]
        self.assertEqual(len(texts), 2968)
        for text, value in zip(texts, expected):
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(str(self.data.width(text)), value, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_official_variations_with_misplaced_or_repeated_selectors(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        variation_text = (self.directory / "emoji-variation-sequences-18.0.0.txt").read_text(
            encoding="utf-8")
        sequences = []
        for line in variation_text.splitlines():
            content = line.partition("#")[0].strip()
            if content:
                sequence, style, trailing = (field.strip() for field in content.split(";"))
                base, selector = (int(code, 16) for code in sequence.split())
                self.assertEqual(trailing, "")
                self.assertEqual(style, {0xFE0E: "text style", 0xFE0F: "emoji style"}[selector])
                sequences.append((base, selector))
        self.assertEqual((len(sequences), len(set(sequences))), (742, 742))
        marks = ("\u0308", "\u093e", "\u20dd")
        for mark, category in zip(marks, ("Mn", "Mc", "Me")):
            self.assertEqual(property_at(self.data.categories, ord(mark)), category)
        misplaced = [chr(base) + mark + chr(selector)
                     for base, selector in sequences for mark in marks]
        repeated = [chr(base) + chr(selector) + chr(second)
                    for base, selector in sequences for second in (0xFE0E, 0xFE0F)]
        texts = misplaced + repeated
        self.assertEqual((len(misplaced), len(repeated), len(set(texts))), (2226, 1484, 3710))
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnsupportedCluster, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unsupported"] * len(texts))

    def test_undefined_ascii_emoji_variations(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        variation_text = (self.directory / "emoji-variation-sequences-18.0.0.txt").read_text(
            encoding="utf-8")
        official = set()
        for line in variation_text.splitlines():
            content = line.partition("#")[0].strip()
            if content:
                sequence, style, trailing = (field.strip() for field in content.split(";"))
                base, selector = (int(code, 16) for code in sequence.split())
                self.assertEqual(trailing, "")
                self.assertEqual(style, {0xFE0E: "text style", 0xFE0F: "emoji style"}[selector])
                official.add((base, selector))
        ascii_bases = range(0x20, 0x7F)
        defined = {(base, selector) for base in ascii_bases
                   for selector in (0xFE0E, 0xFE0F) if (base, selector) in official}
        self.assertEqual(defined, {(ord(base), selector) for base in "#*0123456789"
                                   for selector in (0xFE0E, 0xFE0F)})
        undefined = [(base, selector) for base in ascii_bases
                     for selector in (0xFE0E, 0xFE0F) if (base, selector) not in official]
        self.assertEqual(len(undefined), 166)
        for base, _ in undefined:
            self.assertIn(property_at(self.data.categories, base)[0], "LNPSZ")
        suffixes = ("", "\u0308", "\u093e", "\u20dd")
        for code, category in ((0x0308, "Mn"), (0x093E, "Mc"), (0x20DD, "Me")):
            self.assertEqual(property_at(self.data.categories, code), category)
        texts = [chr(base) + chr(selector) + suffix
                 for base, selector in undefined for suffix in suffixes]
        self.assertEqual(len(texts), 664)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            with self.assertRaises(UnknownWidth, msg=repr(text)):
                self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_all_two_and_three_consonant_combinations(self):
        consonants = range(0x0915, 0x093A)
        texts = [
            "\u094d".join(map(chr, combination))
            for count in (2, 3)
            for combination in itertools.product(consonants, repeat=count)
        ]
        self.assertEqual(len(texts), 1369 + 50653)
        for text in texts:
            self.assertEqual(self.data.width(text), 2, repr(text))
        input_data = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = self.run_driver(input_data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_all_nukta_consonant_virama_consonant_combinations(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        consonants = range(0x0915, 0x093A)
        texts = [
            chr(first) + "\u093c\u094d" + chr(last)
            for first, last in itertools.product(consonants, repeat=2)
        ]
        self.assertEqual(len(texts), 1369)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))

        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(),
                         [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_precomposed_nukta_consonants_and_canonical_forms(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        texts = [
            chr(precomposed) + "\u094d" + chr(consonant)
            for precomposed, _ in NUKTA_CANONICAL_MAPPINGS
            for consonant in range(0x0915, 0x093A)
        ]
        for left_precomposed, left_decomposed in NUKTA_CANONICAL_MAPPINGS:
            left_forms = (chr(left_precomposed), chr(left_decomposed) + "\u093c")
            for right_precomposed, right_decomposed in NUKTA_CANONICAL_MAPPINGS:
                right_forms = (chr(right_precomposed), chr(right_decomposed) + "\u093c")
                texts.extend(left + "\u094d" + right
                             for left in left_forms for right in right_forms)
        self.assertEqual(len(texts), 8 * 37 + 8 * 8 * 4)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))

        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_trailing_precomposed_nukta_consonants_and_canonical_forms(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")

        texts = [
            text
            for consonant in range(0x0915, 0x093A)
            for precomposed, decomposed in NUKTA_CANONICAL_MAPPINGS
            for text in (
                chr(consonant) + "\u094d" + chr(precomposed),
                chr(consonant) + "\u094d" + chr(decomposed) + "\u093c",
            )
        ]
        self.assertEqual(len(texts), 37 * 8 * 2)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))

        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_zwj_conjunct_boundaries_and_widths(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        texts = [
            chr(a) + "\u094d\u200d" + chr(b)
            for a, b in itertools.product(range(0x0915, 0x093A), repeat=2)
        ]
        for (a, b, c), (first, second) in itertools.product(
                itertools.product((0x0915, 0x0924, 0x0939), repeat=3),
                itertools.product(("", "\u200d"), repeat=2)):
            texts.append(chr(a) + "\u094d" + first + chr(b) + "\u094d" + second + chr(c))
        texts.append("क" + "".join("\u094d" + ("\u200d" if n % 2 else "") + "क"
                                     for n in range(99)))
        self.assertEqual(len(texts), 1369 + 108 + 1)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_official_rgi_zwj_sequences(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-zwj-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        texts = []
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, kind, description = (field.strip() for field in content.split(";"))
                self.assertEqual(kind, "RGI_Emoji_ZWJ_Sequence")
                self.assertTrue(description)
                texts.append("".join(chr(int(code, 16)) for code in sequence.split()))
        self.assertEqual(len(texts), 1614)
        self.assertEqual(len(set(texts)), len(texts))
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_official_rgi_sequences_with_combining_marks(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        kinds = {"RGI_Emoji_ZWJ_Sequence": 1614, "RGI_Emoji_Modifier_Sequence": 675,
                 "RGI_Emoji_Tag_Sequence": 3}
        records = {kind: [] for kind in kinds}
        for filename in ("emoji-sequences-18.0.0.txt", "emoji-zwj-sequences-18.0.0.txt"):
            for line in (self.directory / filename).read_text(encoding="utf-8").splitlines():
                content = line.partition("#")[0].strip()
                if content:
                    sequence, kind, description = (field.strip() for field in content.split(";"))
                    if kind in records:
                        self.assertTrue(description)
                        records[kind].append(tuple(int(code, 16) for code in sequence.split()))
        for kind, count in kinds.items():
            self.assertEqual((len(records[kind]), len(set(records[kind]))), (count, count))
        for code, category in ((0x0308, "Mn"), (0x093E, "Mc"), (0x20DD, "Me")):
            self.assertEqual(property_at(self.data.categories, code), category)
            self.assertFalse(has_property(self.data.properties, code, "Variation_Selector"))
        suffixes = ("\u0308", "\u093e", "\u20dd", "\u0308\u093e\u20dd")
        texts = ["".join(map(chr, points)) + suffix
                 for sequences in records.values() for points in sequences for suffix in suffixes]
        self.assertEqual(len(texts), 9168)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_official_tag_sequences_and_nearby_inputs(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        official = []
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, kind, description = (field.strip() for field in content.split(";"))
                if kind == "RGI_Emoji_Tag_Sequence":
                    self.assertTrue(description)
                    official.append(tuple(int(code, 16) for code in sequence.split()))
        expected = {
            (0x1F3F4, 0xE0067, 0xE0062, 0xE0065, 0xE006E, 0xE0067, 0xE007F),
            (0x1F3F4, 0xE0067, 0xE0062, 0xE0073, 0xE0063, 0xE0074, 0xE007F),
            (0x1F3F4, 0xE0067, 0xE0062, 0xE0077, 0xE006C, 0xE0073, 0xE007F),
        }
        self.assertEqual((len(official), set(official)), (3, expected))
        variants = [points[:-1] for points in official]
        variants += [points[:-2] + (0xE007A, 0xE007F) for points in official]
        variants += [points + (0x0308,) for points in official]
        self.assertTrue(set(variants).isdisjoint(expected))
        texts = ["".join(map(chr, points)) for points in official + variants]
        results = ["2"] * 3 + ["unsupported"] * 6 + ["2"] * 3
        for text, value in zip(texts, results):
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            if value == "2":
                self.assertEqual(self.data.width(text), 2, repr(text))
            else:
                with self.assertRaises(UnsupportedCluster, msg=repr(text)):
                    self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), results)

    def test_official_modifier_sequences(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        sequences = []
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, kind, description = (field.strip() for field in content.split(";"))
                if kind == "RGI_Emoji_Modifier_Sequence":
                    self.assertTrue(description)
                    points = tuple(int(code, 16) for code in sequence.split())
                    self.assertEqual(len(points), 2)
                    self.assertTrue(has_property(self.data.emoji, points[0], "Emoji_Modifier_Base"))
                    self.assertTrue(has_property(self.data.emoji, points[1], "Emoji_Modifier"))
                    sequences.append(points)
        self.assertEqual((len(sequences), len(set(sequences))), (675, 675))
        bases = {base for base, _ in sequences}
        self.assertEqual(len(bases), 135)
        self.assertEqual(set(sequences), set(itertools.product(bases, range(0x1F3FB, 0x1F400))))
        self.assertIn((0x1F44D, 0x1F3FD), sequences)
        self.assertNotIn((0x41, 0x1F3FD), sequences)
        texts = ["".join(map(chr, points)) for points in sequences]
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(self.data.width(text), 2, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_official_keycaps_and_nearby_sequences(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        official = set()
        count = 0
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, kind, description = (field.strip() for field in content.split(";"))
                if kind == "Emoji_Keycap_Sequence":
                    self.assertTrue(description)
                    count += 1
                    official.add(tuple(int(code, 16) for code in sequence.split()))
        bases = "#*0123456789"
        expected_official = {(ord(base), 0xFE0F, 0x20E3) for base in bases}
        self.assertEqual((count, official), (12, expected_official))
        texts = [base + selector + "\u20e3" for base in bases
                 for selector in ("\ufe0f", "", "\ufe0e")]
        expected = ["2", "1", "1"] * 12
        self.assertEqual(len(texts), 36)
        for text, value in zip(texts, expected):
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            self.assertEqual(str(self.data.width(text)), value, repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_all_regional_indicator_pairs(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        flags = set()
        count = 0
        for line in lines:
            content = line.partition("#")[0].strip()
            if not content:
                continue
            sequence, kind, description = (field.strip() for field in content.split(";"))
            if kind == "RGI_Emoji_Flag_Sequence":
                self.assertTrue(description)
                flag = tuple(int(code, 16) for code in sequence.split())
                self.assertEqual(len(flag), 2)
                self.assertTrue(all(0x1F1E6 <= code <= 0x1F1FF for code in flag))
                count += 1
                flags.add(flag)
        self.assertEqual((count, len(flags)), (259, 259))
        self.assertIn((0x1F1EF, 0x1F1F5), flags)
        self.assertNotIn((0x1F1E6, 0x1F1E6), flags)
        pairs = list(itertools.product(range(0x1F1E6, 0x1F200), repeat=2))
        texts = ["".join(map(chr, pair)) for pair in pairs]
        texts += [chr(code) for code in range(0x1F1E6, 0x1F200)]
        expected = ["2" if pair in flags else "unknown" for pair in pairs] + ["unknown"] * 26
        self.assertEqual((expected.count("2"), expected.count("unknown")), (259, 443))
        for text, value in zip(texts, expected):
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            if value == "2":
                self.assertEqual(self.data.width(text), 2, repr(text))
            else:
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_regional_indicators_with_combining_marks(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-sequences-18.0.0.txt").read_text(encoding="utf-8").splitlines()
        flags = set()
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, kind, _ = (field.strip() for field in content.split(";"))
                if kind == "RGI_Emoji_Flag_Sequence":
                    flags.add(tuple(int(code, 16) for code in sequence.split()))
        self.assertEqual(len(flags), 259)
        pairs = list(itertools.product(range(0x1F1E6, 0x1F200), repeat=2))
        bases = pairs + [(code,) for code in range(0x1F1E6, 0x1F200)]
        suffixes = ("\u0308", "\u093e", "\u20dd", "\u0308\u093e\u20dd")
        for code, category in ((0x0308, "Mn"), (0x093E, "Mc"), (0x20DD, "Me")):
            self.assertEqual(property_at(self.data.categories, code), category)
            self.assertFalse(has_property(self.data.properties, code, "Variation_Selector"))
        texts = ["".join(map(chr, base)) + suffix for base in bases for suffix in suffixes]
        expected = ["2" if base in flags else "unknown" for base in bases for _ in suffixes]
        self.assertEqual((len(texts), expected.count("2"), expected.count("unknown")),
                         (2808, 1036, 1772))
        for text, value in zip(texts, expected):
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            if value == "2":
                self.assertEqual(self.data.width(text), 2, repr(text))
            else:
                with self.assertRaises(UnknownWidth, msg=repr(text)):
                    self.data.width(text)
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_regional_indicators_with_vs15_or_vs16(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        lines = (self.directory / "emoji-variation-sequences-18.0.0.txt").read_text(
            encoding="utf-8").splitlines()
        official_variations = set()
        for line in lines:
            content = line.partition("#")[0].strip()
            if content:
                sequence, style, _ = (field.strip() for field in content.split(";"))
                self.assertIn(style, ("text style", "emoji style"))
                official_variations.add(tuple(int(code, 16) for code in sequence.split()))
        for code in range(0x1F1E6, 0x1F200):
            for selector in (0xFE0E, 0xFE0F):
                self.assertNotIn((code, selector), official_variations)
        bases = list(itertools.product(range(0x1F1E6, 0x1F200), repeat=2))
        bases += [(code,) for code in range(0x1F1E6, 0x1F200)]
        texts = ["".join(map(chr, base)) + chr(selector) for base in bases
                 for selector in (0xFE0E, 0xFE0F)]
        self.assertEqual(len(texts), 1404)
        for text in texts:
            self.assertEqual(list(grapheme.graphemes(text)), [text], repr(text))
            points = tuple(map(ord, text))
            base, selector = points[:-1], points[-1]
            reasons = []
            if len(base) == 1:
                reasons.append("single regional indicator")
            elif base not in self.data.flags:
                reasons.append("non-RGI flag")
            reasons.append(f"undefined variation U+{base[-1]:04X} U+{selector:04X}")
            with self.assertRaises(UnknownWidth, msg=repr(text)) as raised:
                self.data.width(text)
            self.assertEqual(str(raised.exception), "; ".join(reasons), repr(text))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [f"0,{len(text)}" for text in texts])
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["unknown"] * len(texts))

    def test_long_and_boundary_examples(self):
        for text in ("क्ष्म", "\u0915\u094d\u0924\u094d\u092f\u094d\u0939",
                     "\u094d".join(["क"] * 100)):
            with self.subTest(text=text):
                self.assertEqual(self.data.width(text), 2)
                result = self.run_driver(" ".join(f"{ord(ch):X}" for ch in text) + "\n")
                self.assertEqual((result.returncode, result.stdout), (0, "2\n"), result.stderr)
        for text in ("क्क़", "क्\u0924\u0301", "क्\u200d\u200dत",
                     "क\u200d्त", "क्\u200d", "क़्\u200dत", "क्\u200dक़"):
            with self.subTest(text=text):
                with self.assertRaises(UnsupportedCluster):
                    self.data.width(text)
                result = self.run_driver(" ".join(f"{ord(ch):X}" for ch in text) + "\n")
                self.assertEqual((result.returncode, result.stdout), (0, "unsupported\n"), result.stderr)
        text = "क्\u093a"
        self.assertEqual(self.data.width(text), 1)
        result = self.run_driver(" ".join(f"{ord(ch):X}" for ch in text) + "\n")
        self.assertEqual((result.returncode, result.stdout), (0, "1\n"), result.stderr)

    def test_long_indic_conjunct_lengths(self):
        texts = [
            "\u094d".join(["क"] * consonant_count)
            for consonant_count in (256, 1024, 4096, 16384)
        ]
        for text in texts:
            with self.subTest(codepoints=len(text)):
                self.assertEqual(list(grapheme.graphemes(text)), [text])
                self.assertEqual(self.data.width(text), 2)

        corpus = "".join(
            " ".join(f"{ord(character):X}" for character in text) + "\n"
            for text in texts
        )
        result = self.run_driver(corpus)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["2"] * len(texts))

    def test_zwnj_split_and_each_cluster_width_for_all_pairs(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        pairs = [(chr(a), chr(b)) for a, b in itertools.product(range(0x0915, 0x093A), repeat=2)]
        texts = [a + "\u094d\u200c" + b for a, b in pairs]
        self.assertEqual(len(texts), 1369)
        for (first, second), text in zip(pairs, texts):
            clusters = list(grapheme.graphemes(text))
            self.assertEqual(clusters, [first + "\u094d\u200c", second], repr(text))
            self.assertEqual([self.data.width(cluster) for cluster in clusters], [1, 1], repr(text))

        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["0,3,4"] * len(texts))
        clusters = [cluster for first, second in pairs for cluster in (first + "\u094d\u200c", second)]
        rust_input = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in clusters)
        result = self.run_driver(rust_input)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), ["1"] * (2 * len(texts)))

    def test_zwnj_standalone_following_characters_and_boundaries(self):
        driver_name = os.environ.get("DS_RUST_GRAPHEME_DRIVER")
        if not driver_name:
            self.skipTest("Rust grapheme driver not supplied")
        driver = str(Path(driver_name).resolve())
        texts = []
        expected = []
        for code in range(0x0915, 0x093A):
            prefix = chr(code) + "\u094d\u200c"
            for suffix in ("", "A", "漢", "\u0301"):
                texts.append(prefix + suffix)
                expected.append([prefix + suffix] if suffix == "\u0301"
                                else [prefix] + ([suffix] if suffix else []))
        corpus = "".join(" ".join(f"{ord(ch):X}" for ch in text) + "\n" for text in texts)
        version = subprocess.run([driver, "--version", "--neo"], capture_output=True,
                                 text=True, encoding="utf-8", timeout=10, check=True)
        self.assertEqual(version.stdout.strip(), "icu_segmenter 2.4.0 engine=neo")
        result = subprocess.run([driver, "--neo"], input=corpus, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, check=True)
        self.assertEqual(result.stderr, "")
        boundaries = [[0] + list(itertools.accumulate(map(len, clusters))) for clusters in expected]
        self.assertEqual(result.stdout.splitlines(),
                         [",".join(map(str, positions)) for positions in boundaries])
        for text, clusters in zip(texts, expected):
            self.assertEqual(list(grapheme.graphemes(text)), clusters, repr(text))
        rust_input = "".join(" ".join(f"{ord(ch):X}" for ch in c) + "\n"
                             for group in expected for c in group)
        result = self.run_driver(rust_input)
        self.assertEqual(result.returncode, 0, result.stderr)
        widths = []
        for clusters in expected:
            if len(clusters[0]) == 4:
                with self.assertRaises(UnsupportedCluster):
                    self.data.width(clusters[0])
                widths.append("unsupported")
            else:
                self.assertEqual(self.data.width(clusters[0]), 1)
                widths.append("1")
            if len(clusters) == 2:
                width = 2 if clusters[1] == "漢" else 1
                self.assertEqual(self.data.width(clusters[1]), width)
                widths.append(str(width))
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), widths)

    def test_invalid_input_fails(self):
        for bad in ("D800\n", "110000\n", "NOPE\n"):
            with self.subTest(input=bad):
                result = self.run_driver(bad)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("invalid Unicode scalar", result.stderr)

    def test_each_missing_or_modified_data_file_fails(self):
        names = (
            "DerivedCoreProperties-18.0.0.txt",
            "DerivedGeneralCategory-18.0.0.txt", "EastAsianWidth-18.0.0.txt",
            "PropList-18.0.0.txt", "emoji-data-18.0.0.txt",
            "emoji-variation-sequences-18.0.0.txt", "emoji-sequences-18.0.0.txt",
            "emoji-zwj-sequences-18.0.0.txt",
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for name in names:
                shutil.copyfile(self.directory / name, path / name)
            for name in names:
                with self.subTest(file=name, state="missing"):
                    (path / name).unlink()
                    result = self.run_driver("41\n", path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(name, result.stderr)
                with self.subTest(file=name, state="modified"):
                    (path / name).write_bytes(b"wrong")
                    result = self.run_driver("41\n", path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("unexpected SHA-256", result.stderr)
                    self.assertIn(name, result.stderr)
                shutil.copyfile(self.directory / name, path / name)


if __name__ == "__main__":
    unittest.main()
