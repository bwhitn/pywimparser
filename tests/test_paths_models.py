from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from pywimparser._paths import normalize_archive_path, safe_output_path
from pywimparser.exceptions import ExtractionError, InvalidWimError
from pywimparser.models import (
    WimHeader,
    WimResourceHeader,
    filetime_to_datetime,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("payload/file.txt", "payload/file.txt"),
        ("/payload/file.txt", "payload/file.txt"),
        (r"\payload\file.txt", "payload/file.txt"),
        ("/", ""),
    ],
)
def test_normalize_archive_path_accepts_relative_archive_paths(
    raw: str, expected: str
) -> None:
    assert normalize_archive_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "../escape",
        "payload/../escape",
        "payload/./file",
        "payload//file",
        "C:/Windows/file",
        "C:file",
        "payload/file:stream",
        "payload/NUL.txt",
        "payload/COM1",
        "payload/trailing.",
        "payload/control\x1f",
        "bad\x00name",
    ],
)
def test_normalize_archive_path_rejects_unsafe_paths(raw: str) -> None:
    with pytest.raises(InvalidWimError):
        normalize_archive_path(raw)


def test_safe_output_path_stays_below_destination(tmp_path: Path) -> None:
    destination = tmp_path / "destination"
    destination.mkdir()

    assert safe_output_path(destination, "one/two.txt") == (
        destination / "one" / "two.txt"
    )


def test_safe_output_path_rejects_existing_symlink(tmp_path: Path) -> None:
    destination = tmp_path / "destination"
    outside = tmp_path / "outside"
    destination.mkdir()
    outside.mkdir()
    try:
        (destination / "link").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    with pytest.raises(ExtractionError, match="symbolic link"):
        safe_output_path(destination, "link/file.txt")


def test_safe_output_path_rejects_empty_archive_path(tmp_path: Path) -> None:
    tmp_path.mkdir(exist_ok=True)
    with pytest.raises(InvalidWimError, match="cannot be empty"):
        safe_output_path(tmp_path, "/")


def test_resource_header_decodes_size_and_flags() -> None:
    resource = WimResourceHeader.from_size_and_fields(
        size_and_flags=(0x07 << 56) | 123,
        offset=456,
        uncompressed_size=789,
    )

    assert resource.size_in_wim == 123
    assert resource.offset == 456
    assert resource.uncompressed_size == 789
    assert resource.is_compressed
    assert resource.is_metadata
    assert resource.is_free


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (0, "NONE"),
        (0x00020000, "XPRESS"),
        (0x00040000, "LZX"),
        (0x00080000, "LZMS"),
        (0x000E0000, "LZMS"),
    ],
)
def test_header_reports_compression_format(flags: int, expected: str) -> None:
    empty = WimResourceHeader(0, 0, 0, 0)
    header = WimHeader(
        signature="MSWIM",
        header_size=148,
        version=0,
        flags=flags,
        chunk_size=32768,
        guid="00000000-0000-0000-0000-000000000000",
        part_number=1,
        total_parts=1,
        image_count=1,
        offset_table=empty,
        xml_data=empty,
        boot_metadata=empty,
        boot_index=0,
        integrity_table=empty,
    )

    assert header.compression_format == expected


def test_filetime_conversion_handles_boundaries() -> None:
    assert filetime_to_datetime(0) is None
    assert filetime_to_datetime(-1) is None
    assert filetime_to_datetime(10) == datetime(1601, 1, 1, 0, 0, 0, 1, timezone.utc)
    assert filetime_to_datetime((1 << 64) - 1) is None
