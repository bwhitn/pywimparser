from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pywimparser import ExtractionError, WimParser
from pywimparser import parser as parser_module
from pywimparser.cli import _to_jsonable, main

FIXTURES = Path(__file__).parent / "fixtures"


class FakeNativeBackend:
    def __init__(self) -> None:
        self.fail_parse = False
        self.fail_list = False
        self.fail_extract = False
        self.calls: list[tuple[object, ...]] = []

    @staticmethod
    def backend_available() -> bool:
        return True

    def parse_metadata(self, path: str) -> dict[str, object]:
        self.calls.append(("parse", path))
        if self.fail_parse:
            raise RuntimeError("native parse failed")
        return {
            "backend": "fake-native",
            "header": {"signature": "MSWIM"},
            "images": [
                {
                    "index": 1,
                    "name": "native name",
                    "description": "native description",
                    "directory_count": 2,
                    "file_count": 2,
                    "total_bytes": 25,
                    "version": "10",
                    "architecture": "9",
                }
            ],
            "lookup_entries": [
                {
                    "resource": {
                        "size_in_wim": 1,
                        "offset": 2,
                        "uncompressed_size": 3,
                        "flags": 0,
                    },
                    "part_number": 1,
                    "reference_count": 1,
                    "sha1": "0" * 40,
                }
            ],
            "xml": '<WIM><IMAGE INDEX="1"><DISPLAYNAME>XML display</DISPLAYNAME></IMAGE></WIM>',
        }

    def list_entries(self, path: str, image_index: int) -> list[dict[str, object]]:
        self.calls.append(("list", path, image_index))
        if self.fail_list:
            raise RuntimeError("native list failed")
        return [
            {
                "path": "native.txt",
                "is_directory": False,
                "size": 4,
                "packed_size": 3,
                "modified_unix": 1,
                "created_unix": 2,
                "accessed_unix": 3,
                "attributes": "0x0",
                "method": "COPY",
                "sha1": "a" * 40,
                "links": 1,
            }
        ]

    def extract_all(self, path: str, destination: str, image_index: int) -> None:
        self.calls.append(("extract_all", path, destination, image_index))
        if self.fail_extract:
            raise RuntimeError("native extract failed")

    def extract_paths(
        self,
        path: str,
        destination: str,
        image_index: int,
        paths: list[str],
    ) -> None:
        self.calls.append(
            ("extract_paths", path, destination, image_index, tuple(paths))
        )
        if self.fail_extract:
            raise RuntimeError("native extract failed")


def test_native_metadata_and_listing_are_normalized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = FakeNativeBackend()
    monkeypatch.setattr(parser_module, "_native_backend", backend)
    parser = WimParser(FIXTURES / "sample.wim")

    metadata = parser.parse()
    entries = parser.list_entries(image_index=1)

    assert parser.parse_backend == "fake-native"
    assert metadata.images[0].name == "native name"
    assert metadata.images[0].display_name == "XML display"
    assert metadata.images[0].windows == {"version": "10", "architecture": "9"}
    assert metadata.lookup_entries[0].resource.uncompressed_size == 3
    assert entries[0].path == "native.txt"
    assert entries[0].modified == datetime(1970, 1, 1, 0, 0, 1, tzinfo=timezone.utc)


def test_native_failures_fall_back_for_read_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = FakeNativeBackend()
    backend.fail_parse = True
    backend.fail_list = True
    monkeypatch.setattr(parser_module, "_native_backend", backend)
    parser = WimParser(FIXTURES / "sample.wim")

    metadata = parser.parse()
    entries = parser.list_entries()

    assert parser.parse_backend == "python"
    assert metadata.header.signature == "MSWIM"
    assert {entry.path for entry in entries} >= {
        "payload/hello.txt",
        "payload/nested/deep.txt",
    }


def test_native_header_mapping_is_used_when_raw_header_is_invalid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend = FakeNativeBackend()
    monkeypatch.setattr(parser_module, "_native_backend", backend)
    invalid = tmp_path / "invalid.wim"
    invalid.write_bytes(b"not a WIM")

    metadata = WimParser(invalid).parse()

    assert metadata.header.signature == "MSWIM"
    assert metadata.header.image_count == 0


def test_native_extraction_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend = FakeNativeBackend()
    monkeypatch.setattr(parser_module, "_native_backend", backend)
    parser = WimParser(FIXTURES / "sample.wim")

    parser.extract_all(tmp_path / "all", image_index=1)
    parser.extract([r"payload\hello.txt"], tmp_path / "one", image_index=1)
    assert any(call[0] == "extract_all" for call in backend.calls)
    assert any(
        call[0] == "extract_paths" and call[-1] == ("payload/hello.txt",)
        for call in backend.calls
    )

    backend.fail_extract = True
    with pytest.raises(ExtractionError, match="Native libwim extraction failed"):
        parser.extract_all(tmp_path / "failed")
    with pytest.raises(ExtractionError, match="Native libwim extraction failed"):
        parser.extract(["payload/hello.txt"], tmp_path / "failed-one")


def test_parser_cache_properties_and_force_reload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    parser = WimParser(FIXTURES / "sample.wim")
    first = parser.parse()

    assert parser.parse() is first
    assert parser.parse(force_reload=True) is not first
    assert parser.header.signature == "MSWIM"
    assert parser.images
    assert parser.lookup_entries
    assert parser.extraction_available


@dataclass
class JsonExample:
    path: Path
    when: datetime


def test_to_jsonable_handles_supported_nested_types(tmp_path: Path) -> None:
    value = {
        "items": [JsonExample(tmp_path, datetime(2020, 1, 1, tzinfo=timezone.utc))],
        "plain": 3,
    }

    converted = _to_jsonable(value)

    assert converted == {
        "items": [{"path": str(tmp_path), "when": "2020-01-01T00:00:00+00:00"}],
        "plain": 3,
    }


def test_cli_info_and_list(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    fixture = str(FIXTURES / "sample.wim")

    assert main(["info", fixture]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["header"]["signature"] == "MSWIM"

    assert main(["list", fixture, "--image", "1"]) == 0
    output = capsys.readouterr().out
    assert "file\t15\tpayload/hello.txt" in output


def test_cli_extract_all_and_selected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    fixture = str(FIXTURES / "sample.wim")

    all_destination = tmp_path / "all"
    assert main(["extract", fixture, str(all_destination)]) == 0
    assert (all_destination / "payload" / "nested" / "deep.txt").exists()

    selected_destination = tmp_path / "selected"
    assert (
        main(
            [
                "extract",
                fixture,
                str(selected_destination),
                "--path",
                "payload/hello.txt",
            ]
        )
        == 0
    )
    assert (selected_destination / "payload" / "hello.txt").exists()
    assert not (selected_destination / "payload" / "nested" / "deep.txt").exists()


def test_cli_reports_domain_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    invalid = tmp_path / "invalid.wim"
    invalid.write_bytes(b"invalid")

    assert main(["info", str(invalid)]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_requires_a_command() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main([])
    assert exc_info.value.code == 2
