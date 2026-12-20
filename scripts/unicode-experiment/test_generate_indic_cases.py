import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from generate_indic_cases import generate_cases, main, verify_properties


class IndicCaseTests(unittest.TestCase):
    def test_complete_combinations_and_expected_boundaries(self):
        cases = list(generate_cases())
        self.assertEqual(len(cases), 37**2 + 37**3 + 37**2)
        self.assertEqual(cases[0], "÷ 0915 × 094D × 0915 ÷")
        self.assertEqual(cases[37**2], "÷ 0915 × 094D × 0915 × 094D × 0915 ÷")
        self.assertEqual(cases[37**2 + 37**3], "÷ 0915 × 094D × 200C ÷ 0915 ÷")
        self.assertEqual(cases[-1], "÷ 0939 × 094D × 200C ÷ 0939 ÷")
        self.assertEqual(len(set(cases)), len(cases))

    def test_rejects_wrong_checksum_or_missing_properties(self):
        data = b"0915..0939 ; InCB; Consonant\n094D ; InCB; Linker\n200D ; InCB; Extend\n"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify_properties(data)
        with patch("generate_indic_cases.DATA_SHA256", hashlib.sha256(data).hexdigest()):
            verify_properties(data)
        incomplete = b"0915..0938 ; InCB; Consonant\n094D ; InCB; Linker\n200D ; InCB; Extend\n"
        with patch("generate_indic_cases.DATA_SHA256", hashlib.sha256(incomplete).hexdigest()):
            with self.assertRaisesRegex(ValueError, "U\\+0939"):
                verify_properties(incomplete)
        duplicate = data + b"0915 ; InCB; Consonant\n"
        with patch("generate_indic_cases.DATA_SHA256", hashlib.sha256(duplicate).hexdigest()):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                verify_properties(duplicate)
        missing_zwj = b"0915..0939 ; InCB; Consonant\n094D ; InCB; Linker\n"
        with patch("generate_indic_cases.DATA_SHA256", hashlib.sha256(missing_zwj).hexdigest()):
            with self.assertRaisesRegex(ValueError, "U\\+200D"):
                verify_properties(missing_zwj)

    def test_bad_input_emits_no_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "properties.txt"
            path.write_bytes(b"not Unicode data")
            output, errors = io.StringIO(), io.StringIO()
            with patch("sys.argv", ["generate_indic_cases.py", str(path)]), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                self.assertEqual(main(), 2)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("SHA-256", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
