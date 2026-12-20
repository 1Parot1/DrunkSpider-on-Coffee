import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from check_graphemes import check, main, parse_case, read_cases


class ConformanceTests(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(parse_case("÷ 0041 ÷ 1F577 × FE0F ÷ 0042 ÷ # example"), ("A🕷️B", [0, 1, 3, 4]))
        self.assertEqual(parse_case("÷ 000D × 000A ÷"), ("\r\n", [0, 2]))
        self.assertIsNone(parse_case("# comment"))

    def test_invalid_cases_are_rejected(self):
        for line in ("÷ 0041 ×", "× 0041 ÷", "÷ 0041 ? 0042 ÷", "÷ D800 ÷", "÷ 110000 ÷", "÷ 0041", "÷ 0041 ÷ 0042"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_case(line)

    def test_failures_and_result_count(self):
        cases = [(12, "A🕷️B", [0, 1, 3, 4])]
        self.assertEqual(check(cases, [[0, 1, 3, 4]], "test"), 0)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(check(cases, [[0, 1, 2, 3, 4]], "test"), 1)
        self.assertIn("line 12: U+0041 U+1F577 U+FE0F U+0042", stderr.getvalue())
        self.assertIn("expected [0, 1, 3, 4]; actual [0, 1, 2, 3, 4]", stderr.getvalue())
        with self.assertRaises(ValueError):
            check(cases, [], "test")

    def test_bad_or_empty_corpus_is_not_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.txt"
            for content in ("# only comments\n", "÷ 0041 ÷\n÷ D800 ÷\n"):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        read_cases(path)

    def test_driver_engine_handshake_and_selection(self):
        fake_grapheme = SimpleNamespace(graphemes=lambda text: list(text))
        with tempfile.TemporaryDirectory() as directory:
            corpus = Path(directory) / "test.txt"
            corpus.write_text("÷ 0041 ÷\n", encoding="utf-8")
            for engine, engine_args in (("default", []), ("neo", ["--neo"])):
                with self.subTest(engine=engine):
                    argv = ["check_graphemes.py", str(corpus), "--rust-driver", "/driver",
                            "--rust-engine", engine]
                    outputs = [SimpleNamespace(stdout=f"icu_segmenter 2.4.0 engine={engine}\n"),
                               SimpleNamespace(stdout="0,1\n")]
                    with patch("sys.argv", argv), patch.dict("sys.modules", grapheme=fake_grapheme), \
                            patch("importlib.metadata.version", return_value="0.11.0"), \
                            patch("subprocess.run", side_effect=outputs) as run, \
                            contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(main(), 0)
                    self.assertEqual(run.call_args_list[0].args[0], ["/driver", "--version", *engine_args])
                    self.assertEqual(run.call_args_list[1].args[0], ["/driver", *engine_args])

    def test_wrong_driver_engine_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            corpus = Path(directory) / "test.txt"
            corpus.write_text("÷ 0041 ÷\n", encoding="utf-8")
            argv = ["check_graphemes.py", str(corpus), "--rust-driver", "/driver", "--rust-engine", "neo"]
            with patch("sys.argv", argv), \
                    patch.dict("sys.modules", grapheme=SimpleNamespace(graphemes=lambda text: list(text))), \
                    patch("importlib.metadata.version", return_value="0.11.0"), \
                    patch("subprocess.run", return_value=SimpleNamespace(
                        stdout="icu_segmenter 2.4.0 engine=default\n")) as run, \
                    contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(main(), 2)
            self.assertIn("unexpected Rust driver version", stderr.getvalue())
            self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
