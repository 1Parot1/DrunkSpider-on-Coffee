import tempfile
import unittest
from pathlib import Path

from scripts.source_release import verify_markdown_links


class VerifyMarkdownLinksTests(unittest.TestCase):
    def test_accepts_existing_local_external_and_anchor_links(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "[local](guide.md)\n"
                "[external](https://example.invalid/guide)\n"
                "[section](#usage)\n",
                encoding="utf-8",
            )
            (root / "guide.md").write_text("# Guide\n", encoding="utf-8")

            self.assertEqual(verify_markdown_links(root), 1)

    def test_rejects_missing_local_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "[missing](missing.md)\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, r"README\.md:1 -> missing\.md"):
                verify_markdown_links(root)

    def test_rejects_target_outside_archive_even_if_it_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "archive"
            root.mkdir()
            (base / "outside.md").write_text("# Outside\n", encoding="utf-8")
            (root / "README.md").write_text(
                "[outside](../outside.md)\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "outside source archive"):
                verify_markdown_links(root)


if __name__ == "__main__":
    unittest.main()
