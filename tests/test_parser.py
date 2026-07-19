from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pywimparser import InvalidWimError, WimParser


class WimParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        fixtures_dir = Path(__file__).parent / "fixtures"
        cls.fixture_wim = fixtures_dir / "sample.wim"
        cls.fixture_xpress_wim = fixtures_dir / "sample_xpress.wim"
        cls.fixture_lzx_wim = fixtures_dir / "sample_lzx.wim"
        cls.fixture_lzms_wim = fixtures_dir / "sample_lzms.wim"
        if not cls.fixture_wim.exists():
            raise unittest.SkipTest(f"Fixture missing: {cls.fixture_wim}")
        if not cls.fixture_xpress_wim.exists():
            raise unittest.SkipTest(f"Fixture missing: {cls.fixture_xpress_wim}")
        if not cls.fixture_lzx_wim.exists():
            raise unittest.SkipTest(f"Fixture missing: {cls.fixture_lzx_wim}")
        if not cls.fixture_lzms_wim.exists():
            raise unittest.SkipTest(f"Fixture missing: {cls.fixture_lzms_wim}")

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.parser = WimParser(self.fixture_wim)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_parse_reads_header_and_images(self) -> None:
        metadata = self.parser.parse()

        if self.parser.native_backend_available:
            self.assertEqual(self.parser.parse_backend, "libwim-c")
        else:
            self.assertEqual(self.parser.parse_backend, "python")
        self.assertEqual(metadata.header.signature, "MSWIM")
        self.assertGreaterEqual(metadata.header.image_count, 1)
        self.assertGreaterEqual(len(metadata.images), 1)

        first_image = metadata.images[0]
        self.assertGreaterEqual(first_image.directory_count or 0, 1)
        self.assertGreaterEqual(first_image.file_count or 0, 2)

    def test_lookup_table_is_parsed(self) -> None:
        metadata = self.parser.parse()

        self.assertGreaterEqual(len(metadata.lookup_entries), 1)
        self.assertTrue(
            all(entry.reference_count >= 1 for entry in metadata.lookup_entries)
        )

    def test_list_entries(self) -> None:
        entries = self.parser.list_entries()
        entry_paths = {entry.path for entry in entries}

        self.assertIn("payload", entry_paths)
        self.assertIn("payload/hello.txt", entry_paths)
        self.assertIn("payload/nested/deep.txt", entry_paths)

    def test_extract_all(self) -> None:
        destination = self.root / "extract-all"
        self.parser.extract_all(destination)

        hello_path = destination / "payload" / "hello.txt"
        deep_path = destination / "payload" / "nested" / "deep.txt"

        self.assertTrue(hello_path.exists())
        self.assertTrue(deep_path.exists())
        self.assertEqual(hello_path.read_text(encoding="utf-8"), "hello from wim\n")
        self.assertEqual(deep_path.read_text(encoding="utf-8"), "deep file\n")

    def test_extract_selected_paths(self) -> None:
        destination = self.root / "extract-one"
        self.parser.extract(["payload/hello.txt"], destination)

        hello_path = destination / "payload" / "hello.txt"
        deep_path = destination / "payload" / "nested" / "deep.txt"

        self.assertTrue(hello_path.exists())
        self.assertFalse(deep_path.exists())

    def test_extract_all_xpress_fixture(self) -> None:
        if not self.parser.native_backend_available:
            raise unittest.SkipTest("native libwim backend unavailable")

        parser = WimParser(self.fixture_xpress_wim)
        metadata = parser.parse()
        self.assertEqual(metadata.header.compression_format, "XPRESS")

        destination = self.root / "extract-xpress"
        parser.extract_all(destination)

        hello_path = destination / "payload" / "hello.txt"
        deep_path = destination / "payload" / "nested" / "deep.txt"

        self.assertTrue(hello_path.exists())
        self.assertTrue(deep_path.exists())
        self.assertEqual(hello_path.read_text(encoding="utf-8"), "hello from wim\n")
        self.assertEqual(deep_path.read_text(encoding="utf-8"), "deep file\n")

    def test_extract_all_lzx_fixture(self) -> None:
        if not self.parser.native_backend_available:
            raise unittest.SkipTest("native libwim backend unavailable")

        parser = WimParser(self.fixture_lzx_wim)
        metadata = parser.parse()
        self.assertEqual(metadata.header.compression_format, "LZX")

        destination = self.root / "extract-lzx"
        parser.extract_all(destination)

        hello_path = destination / "payload" / "hello.txt"
        deep_path = destination / "payload" / "nested" / "deep.txt"

        self.assertTrue(hello_path.exists())
        self.assertTrue(deep_path.exists())
        self.assertEqual(hello_path.read_text(encoding="utf-8"), "hello from wim\n")
        self.assertEqual(deep_path.read_text(encoding="utf-8"), "deep file\n")

    def test_extract_all_lzms_fixture(self) -> None:
        if not self.parser.native_backend_available:
            raise unittest.SkipTest("native libwim backend unavailable")

        parser = WimParser(self.fixture_lzms_wim)
        metadata = parser.parse()
        self.assertEqual(metadata.header.compression_format, "LZMS")

        destination = self.root / "extract-lzms"
        parser.extract_all(destination)

        hello_path = destination / "payload" / "hello.txt"
        deep_path = destination / "payload" / "nested" / "deep.txt"

        self.assertTrue(hello_path.exists())
        self.assertTrue(deep_path.exists())
        self.assertEqual(hello_path.read_text(encoding="utf-8"), "hello from wim\n")
        self.assertEqual(deep_path.read_text(encoding="utf-8"), "deep file\n")

    def test_backend_availability_properties(self) -> None:
        self.assertIsInstance(self.parser.native_backend_available, bool)
        self.assertIsInstance(self.parser.rust_backend_available, bool)

    def test_invalid_signature_raises(self) -> None:
        bad_file = self.root / "not-a-wim.bin"
        bad_file.write_bytes(b"this is not a wim")

        with self.assertRaises(InvalidWimError):
            WimParser(bad_file).parse()


if __name__ == "__main__":
    unittest.main()
