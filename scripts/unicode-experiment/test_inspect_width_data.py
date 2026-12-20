import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inspect_width_data import (
    has_property, inspect, main, parse_properties, parse_range, parse_variations,
    property_at, read_verified,
)


class PropertyInspectionTests(unittest.TestCase):
    def test_ranges_and_defaults(self):
        data = parse_properties("# comment\n0041..005A ; Na # letters\n")
        self.assertEqual(property_at(data, 0x41), "Na")
        self.assertEqual(property_at(data, 0x5A), "Na")
        self.assertEqual(property_at(data, 0x378, "N"), "N")
        with self.assertRaisesRegex(ValueError, "missing property"):
            property_at(data, 0x378)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            property_at(data + [(0x41, 0x41, "W")], 0x41)
        self.assertTrue(has_property(data, 0x41, "Na"))
        self.assertFalse(has_property(data, 0x41, "W"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            has_property(data + data, 0x41, "Na")

    def test_bad_ranges_and_records(self):
        for value in ("", "005A..0041", "110000", "-1", "1..2..3", "XX"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_range(value)
        for text in ("", "0041", "0041 ;\n", "0041 ; Na ; extra"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_properties(text)

    def test_variation_sequence_format(self):
        data = "00A9 FE0E ; text style; # comment\n00A9 FE0F ; emoji style;\n"
        self.assertEqual(parse_variations(data), {(0xA9, 0xFE0E), (0xA9, 0xFE0F)})
        for text in ("", "00A9 FE0F ; text style;", "00A9 ; text style;",
                     "110000 FE0F ; emoji style;", data + data):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_variations(text)

    def test_missing_and_modified_files_fail_without_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for modified in (False, True):
                if modified:
                    (path / "EastAsianWidth-18.0.0.txt").write_text("wrong", encoding="utf-8")
                output, errors = io.StringIO(), io.StringIO()
                with patch("sys.argv", ["inspect_width_data.py", directory]), \
                        contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                    self.assertEqual(main(), 2)
                self.assertEqual(output.getvalue(), "")
                self.assertIn("property inspection failed", errors.getvalue())

    @unittest.skipUnless(os.environ.get("DS_UNICODE_DATA"), "official data directory not supplied")
    def test_official_data_examples(self):
        rows = {row[0]: row[1:] for row in inspect(Path(os.environ["DS_UNICODE_DATA"]))}
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0x002D], ("Pd", "Na", False, False, False, False))
        self.assertEqual(rows[0x0041], ("Lu", "Na", False, False, False, False))
        self.assertEqual(rows[0x00A9], ("So", "N", False, False, True, True))
        self.assertEqual(rows[0x0301], ("Mn", "A", False, False, False, False))
        self.assertEqual(rows[0x0378], ("Cn", "N", False, False, False, False))
        self.assertEqual(rows[0x2192], ("Sm", "A", False, False, False, False))
        self.assertEqual(rows[0x6F22], ("Lo", "W", False, False, False, False))
        self.assertEqual(rows[0xE000], ("Co", "A", False, False, False, False))
        self.assertEqual(rows[0xFDD0], ("Cn", "N", True, False, False, False))
        self.assertEqual(rows[0x1F577], ("So", "N", False, False, True, True))
        self.assertEqual(rows[0x1F6D9], ("So", "W", False, True, False, False))
        self.assertEqual(rows[0x2FA1E], ("Cn", "W", False, False, False, False))

    @unittest.skipUnless(os.environ.get("DS_UNICODE_DATA"), "official data directory not supplied")
    def test_official_bidi_control_set_matches_embedded_list(self):
        directory = Path(os.environ["DS_UNICODE_DATA"])
        records = parse_properties(read_verified(directory, "PropList-18.0.0.txt"))
        official = {
            codepoint
            for start, end, property_name in records
            if property_name == "Bidi_Control"
            for codepoint in range(start, end + 1)
        }
        embedded = {
            0x061C, 0x200E, 0x200F,
            0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
            0x2066, 0x2067, 0x2068, 0x2069,
        }
        self.assertEqual(official, embedded)


if __name__ == "__main__":
    unittest.main()
