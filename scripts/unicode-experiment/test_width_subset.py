import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from width_subset import UnknownWidth, UnsupportedCluster, WidthData, basic_emoji_singles, emoji_keycaps, indic_conjunct, rgi_flags, rgi_modifiers, rgi_tags, rgi_zwj_sequences


class BasicEmojiTests(unittest.TestCase):
    def test_unknown_width_reasons_distinguish_codepoint_categories(self):
        data = WidthData(
            categories=[
                (0x0378, 0x0378, "Cn"),
                (0xE000, 0xE000, "Co"),
                (0xFDD0, 0xFDD0, "Cn"),
                (0xFE0F, 0xFE0F, "Mn"),
            ],
            east_asian=[],
            properties=[
                (0xFDD0, 0xFDD0, "Noncharacter_Code_Point"),
                (0xFE0F, 0xFE0F, "Variation_Selector"),
            ],
            emoji=[],
            variations=set(),
            basic_emoji=[],
            flags=set(),
            keycaps=set(),
            modifiers=set(),
            tags=set(),
            rgi_zwj=set(),
        )
        for character, expected in (
            ("\u0378", "unassigned code point U+0378"),
            ("\ue000", "private-use code point U+E000"),
            ("\ufdd0", "noncharacter U+FDD0"),
        ):
            with self.subTest(expected=expected), self.assertRaises(UnknownWidth) as raised:
                data.width(character)
            self.assertEqual(str(raised.exception), expected)
        with self.assertRaises(UnknownWidth) as raised:
            data.width("\u0378\ufe0f")
        self.assertEqual(
            str(raised.exception),
            "unassigned code point U+0378; undefined variation U+0378 U+FE0F",
        )
        with self.assertRaises(UnknownWidth) as raised:
            data.width("\ufdd0\ufe0f")
        self.assertEqual(str(raised.exception), "noncharacter U+FDD0")

    def test_singles_ignore_multi_codepoint_sequences(self):
        ranges = basic_emoji_singles(
            "2614..2615 ; Basic_Emoji ; umbrella..coffee\n"
            "00A9 FE0F ; Basic_Emoji ; copyright\n"
            "1F44D 1F3FD ; RGI_Emoji_Modifier_Sequence ; thumbs up\n"
        )
        self.assertEqual(ranges, [(0x2614, 0x2615, "Basic_Emoji")])

    def test_invalid_or_empty_input(self):
        for text in ("", "2614 ; Basic_Emoji", "2615..2614 ; Basic_Emoji ; x"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                basic_emoji_singles(text)

    def test_indic_joiner_pattern_boundaries(self):
        for points in ([0x915, 0x94D, 0x200D, 0x924],
                       [0x915, 0x94D, 0x924, 0x94D, 0x200D, 0x92F]):
            self.assertTrue(indic_conjunct(points))
        for points in ([], [0x915], [0x915, 0x200D, 0x94D, 0x924],
                       [0x915, 0x94D, 0x200D, 0x200D, 0x924],
                       [0x915, 0x94D, 0x200D], [0x915, 0x94D, 0x200D, 0x958]):
            with self.subTest(points=points):
                self.assertFalse(indic_conjunct(points))

    def test_zwj_parser_rejects_bad_or_duplicate_sequences(self):
        record = "1F469 200D 1F4BB ; RGI_Emoji_ZWJ_Sequence ; woman technologist\n"
        self.assertEqual(rgi_zwj_sequences(record), {(0x1F469, 0x200D, 0x1F4BB)})
        for text in ("", record + record, "1F469 200D D800 ; RGI_Emoji_ZWJ_Sequence ; x",
                     "1F469 200D 1F4BB ; wrong ; x", "1F469 1F4BB ; RGI_Emoji_ZWJ_Sequence ; x",
                     "1F469 200D 1F4BB ; RGI_Emoji_ZWJ_Sequence ;"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rgi_zwj_sequences(text)

    def test_flag_parser_rejects_bad_or_duplicate_sequences(self):
        record = "1F1EF 1F1F5 ; RGI_Emoji_Flag_Sequence ; Japan\n"
        self.assertEqual(rgi_flags(record), {(0x1F1EF, 0x1F1F5)})
        for text in ("", record + record, "1F1EF D800 ; RGI_Emoji_Flag_Sequence ; x",
                     "1F1EF ; RGI_Emoji_Flag_Sequence ; x",
                     "1F1EF 1F1F5 1F1E6 ; RGI_Emoji_Flag_Sequence ; x",
                     "1F1EF +1F1F5 ; RGI_Emoji_Flag_Sequence ; x",
                     "1F1EF 1F1F5 ; RGI_Emoji_Flag_Sequence ;"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rgi_flags(text)

    def test_keycap_parser_rejects_bad_or_duplicate_sequences(self):
        record = "0031 FE0F 20E3 ; Emoji_Keycap_Sequence ; keycap one\n"
        self.assertEqual(emoji_keycaps(record), {(0x31, 0xFE0F, 0x20E3)})
        for text in ("", record + record, "0031 20E3 ; Emoji_Keycap_Sequence ; x",
                     "0031 FE0E 20E3 ; Emoji_Keycap_Sequence ; x",
                     "0041 FE0F 20E3 ; Emoji_Keycap_Sequence ; x",
                     "0031 FE0F +20E3 ; Emoji_Keycap_Sequence ; x",
                     "0031 FE0F 20E3 ; Emoji_Keycap_Sequence ;"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                emoji_keycaps(text)

    def test_modifier_parser_rejects_bad_or_duplicate_sequences(self):
        emoji = [(0x1F44D, 0x1F44D, "Emoji_Modifier_Base"),
                 (0x1F3FB, 0x1F3FF, "Emoji_Modifier")]
        record = "1F44D 1F3FD ; RGI_Emoji_Modifier_Sequence ; thumbs up\n"
        self.assertEqual(rgi_modifiers(record, emoji), {(0x1F44D, 0x1F3FD)})
        for text in ("", record + record, "D800 1F3FD ; RGI_Emoji_Modifier_Sequence ; x",
                     "0041 1F3FD ; RGI_Emoji_Modifier_Sequence ; x",
                     "1F44D 1F3FA ; RGI_Emoji_Modifier_Sequence ; x",
                     "1F44D +1F3FD ; RGI_Emoji_Modifier_Sequence ; x",
                     "1F44D 1F3FD 0308 ; RGI_Emoji_Modifier_Sequence ; x",
                     "1F44D 1F3FD ; RGI_Emoji_Modifier_Sequence ;"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rgi_modifiers(text, emoji)

    def test_tag_parser_rejects_bad_or_duplicate_sequences(self):
        record = "1F3F4 E0067 E0062 E0065 E006E E0067 E007F ; RGI_Emoji_Tag_Sequence ; England\n"
        self.assertEqual(len(rgi_tags(record)), 1)
        for text in ("", record + record, "1F3F4 E0067 ; RGI_Emoji_Tag_Sequence ; x",
                     "1F3F4 E007F ; RGI_Emoji_Tag_Sequence ; x",
                     "1F3F4 D800 E007F ; RGI_Emoji_Tag_Sequence ; x",
                     "1F3F4 +E0067 E007F ; RGI_Emoji_Tag_Sequence ; x",
                     "1F3F3 E0067 E007F ; RGI_Emoji_Tag_Sequence ; x",
                     "1F3F4 E0067 E007F ; RGI_Emoji_Tag_Sequence ;"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                rgi_tags(text)


@unittest.skipUnless(os.environ.get("DS_UNICODE_DATA"), "official data directory not supplied")
class WidthSubsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = WidthData.load(Path(os.environ["DS_UNICODE_DATA"]))

    def test_independent_expected_widths(self):
        cases = {
            "A": 1, "A\u0301": 1, "A\u0301\u0308": 1,
            "漢": 2, "漢\u0301": 2, "→": 1,
            "©": 1, "©\ufe0e": 1, "©\ufe0f": 2,
            "🕷": 1, "🕷\ufe0e": 1, "🕷\ufe0f": 2,
            "🕷\ufe0f\u0301": 2, "☕": 2, "☕\ufe0e": 2, "☕\ufe0f": 2, "🛙": 2,
            "क्\u200c": 1, "👩\u200d💻": 2, "🇯🇵": 2,
            "🇯🇵\u0308": 2, "🇯🇵\u093e\u20dd": 2,
            "1\ufe0f\u20e3": 2, "#\ufe0f\u20e3": 2,
            "1\u20e3": 1, "1\ufe0e\u20e3": 1, "1\ufe0f\u20e3\u0308": 2,
            "👍🏽": 2, "☝🏿": 2, "👍🏽\u0308": 2, "👩\u200d💻\u0301": 2,
            "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f": 2,
            "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f\u0308": 2,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.data.width(text), expected)

    def test_unknown_is_not_inferred_from_east_asian_width(self):
        for text in ("\u0378", "\ue000", "\ufdd0", "\U0002fa1e", "-\ufe0e", "-\ufe0f",
                     "🇦", "🇦🇦", "🇦\u0308", "🇦🇦\u0308",
                     "🇯🇵\ufe0e", "🇯🇵\ufe0f", "🇦\ufe0f", "🇦🇦\ufe0f"):
            with self.subTest(text=text), self.assertRaises(UnknownWidth):
                self.data.width(text)

    def test_out_of_scope_is_not_guessed(self):
        for text in ("", "AB", "\u0301", "A🏽", "🏽", "👍🏽🏽",
                     "👩\u200d🕷", "👩\u200d🕷\u0308",
                     "👍🏽\ufe0f", "👍🏽\u0308\ufe0f", "👍🏽\ufe0f\u0308",
                     "👩\u200d💻\u180b", "👩\u200d💻\U000e0100",
                     "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067",
                     "\U0001f3f4\U000e0067\U000e0062\U000e0065\U000e006e\U000e007a\U000e007f",
                     "🇯🇵\u180b", "🇯🇵\ufe00", "🇯🇵\U000e0100",
                     "🇯🇵\u0308\ufe0f", "🇯🇵\ufe0f\u0308", "🇯🇵\ufe0f\ufe0f",
                     "क्\u0958", "क\u200c", "क्\u200c\u0301",
                     "A\u180b", "A\u180f", "©\ufe0f\u180b", "1\ufe0f\u20e3\u180b",
                     "A\ufe00", "A\U000e0100", "A\u0301\ufe0f"):
            with self.subTest(text=text), self.assertRaises(UnsupportedCluster):
                self.data.width(text)

    def test_defined_regional_indicator_variation_is_not_guessed(self):
        data = replace(self.data, variations=self.data.variations | {(0x1F1F5, 0xFE0F)})
        with self.assertRaises(UnsupportedCluster):
            data.width("🇯🇵\ufe0f")

    def test_data_errors_are_explicit(self):
        directory = Path(os.environ["DS_UNICODE_DATA"])
        with patch("width_subset.version", return_value="0.10.0"):
            with self.assertRaisesRegex(ValueError, "graphemeu"):
                WidthData.load(directory)
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(OSError):
                WidthData.load(Path(temp))
        with patch("width_subset.EMOJI_SEQUENCES_SHA256", "incorrect"):
            with self.assertRaisesRegex(ValueError, "unexpected SHA-256"):
                WidthData.load(directory)


if __name__ == "__main__":
    unittest.main()
