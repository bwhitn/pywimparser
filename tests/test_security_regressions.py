from __future__ import annotations

from pathlib import Path

import pytest

from pywimparser import InvalidWimError, WimParser
from pywimparser import parser as parser_module
from pywimparser.models import WimArchiveMetadata, WimLookupEntry, WimResourceHeader

FIXTURE = Path(__file__).parent / "fixtures" / "sample.wim"


def test_extract_rejects_empty_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    with pytest.raises(InvalidWimError, match=r"extract_all\(\)"):
        WimParser(FIXTURE).extract([], "unused")


@pytest.mark.parametrize("path", ["../escape", "payload/../../escape", "C:/escape"])
def test_extract_rejects_traversal_before_creating_destination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    destination = tmp_path / "destination"

    with pytest.raises(InvalidWimError):
        WimParser(FIXTURE).extract([path], destination)

    assert not destination.exists()
    assert not (tmp_path / "escape").exists()


def test_write_files_rejects_resource_hash_mismatch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parser = WimParser(FIXTURE)
    parser._raw_data = b"payload"
    resource = WimResourceHeader(7, 0, 7, 0)
    metadata = WimArchiveMetadata(
        path=FIXTURE,
        header=parser_module._header_from_mapping({}),
        xml=None,
        images=[],
        lookup_entries=[],
    )
    monkeypatch.setattr(parser, "parse", lambda: metadata)
    file_ref = parser_module._ExtractableFile(
        path="safe.txt",
        hash_hex="f" * 40,
        lookup=WimLookupEntry(resource, 1, 1, "f" * 40),
    )

    with pytest.raises(InvalidWimError, match="hash mismatch"):
        parser._write_files(tmp_path / "out", files=[file_ref], directories=[])
    assert not (tmp_path / "out" / "safe.txt").exists()


def test_write_files_rejects_malicious_archive_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parser = WimParser(FIXTURE)
    parser._raw_data = b"payload"
    resource = WimResourceHeader(7, 0, 7, 0)
    metadata = WimArchiveMetadata(
        path=FIXTURE,
        header=parser_module._header_from_mapping({}),
        xml=None,
        images=[],
        lookup_entries=[],
    )
    monkeypatch.setattr(parser, "parse", lambda: metadata)
    file_ref = parser_module._ExtractableFile(
        path="../escaped.txt",
        hash_hex="0" * 40,
        lookup=WimLookupEntry(resource, 1, 1, "0" * 40),
    )

    with pytest.raises(InvalidWimError, match="Unsafe archive path"):
        parser._write_files(tmp_path / "out", files=[file_ref], directories=[])
    assert not (tmp_path / "escaped.txt").exists()


def test_invalid_image_indexes_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    parser = WimParser(FIXTURE)

    with pytest.raises(InvalidWimError, match="out of range"):
        parser.list_entries(image_index=0)
    with pytest.raises(InvalidWimError, match="out of range"):
        parser.list_entries(image_index=999)


def test_missing_selected_path_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    with pytest.raises(InvalidWimError, match="Path not found"):
        WimParser(FIXTURE).extract(["missing.txt"], "unused")
