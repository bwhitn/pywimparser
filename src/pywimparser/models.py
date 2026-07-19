"""Data models for WIM parsing results."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_RESOURCE_SIZE_MASK = (1 << 56) - 1
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class WimResourceHeader:
    """Represents a resource descriptor stored in a WIM."""

    size_in_wim: int
    offset: int
    uncompressed_size: int
    flags: int

    @property
    def is_compressed(self) -> bool:
        return bool(self.flags & 0x04)

    @property
    def is_metadata(self) -> bool:
        return bool(self.flags & 0x02)

    @property
    def is_free(self) -> bool:
        return bool(self.flags & 0x01)

    @classmethod
    def from_size_and_fields(
        cls,
        *,
        size_and_flags: int,
        offset: int,
        uncompressed_size: int,
    ) -> WimResourceHeader:
        return cls(
            size_in_wim=size_and_flags & _RESOURCE_SIZE_MASK,
            offset=offset,
            uncompressed_size=uncompressed_size,
            flags=(size_and_flags >> 56) & 0xFF,
        )


@dataclass(frozen=True)
class WimHeader:
    """Decoded WIM file header."""

    signature: str
    header_size: int
    version: int
    flags: int
    chunk_size: int
    guid: str
    part_number: int
    total_parts: int
    image_count: int
    offset_table: WimResourceHeader
    xml_data: WimResourceHeader
    boot_metadata: WimResourceHeader
    boot_index: int
    integrity_table: WimResourceHeader

    @property
    def compression_format(self) -> str:
        if self.flags & 0x00080000:
            return "LZMS"
        if self.flags & 0x00040000:
            return "LZX"
        if self.flags & 0x00020000:
            return "XPRESS"
        return "NONE"


@dataclass(frozen=True)
class WimLookupEntry:
    """Entry in the WIM lookup/offset table."""

    resource: WimResourceHeader
    part_number: int
    reference_count: int
    sha1: str


@dataclass(frozen=True)
class WimImageMetadata:
    """Image metadata extracted from XML."""

    index: int
    name: str | None
    description: str | None
    display_name: str | None
    display_description: str | None
    directory_count: int | None
    file_count: int | None
    total_bytes: int | None
    creation_time: datetime | None
    last_modification_time: datetime | None
    windows: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WimFileEntry:
    """Entry returned by native WIM metadata traversal."""

    path: str
    is_directory: bool
    size: int | None
    packed_size: int | None
    modified: datetime | None
    created: datetime | None
    accessed: datetime | None
    attributes: str | None
    method: str | None
    sha1: str | None
    links: int | None


@dataclass(frozen=True)
class WimArchiveMetadata:
    """Top-level metadata returned by :meth:`WimParser.parse`."""

    path: Path
    header: WimHeader
    xml: str | None
    images: list[WimImageMetadata]
    lookup_entries: list[WimLookupEntry]


def filetime_to_datetime(value: int) -> datetime | None:
    """Convert a Windows FILETIME integer to UTC datetime."""

    if value <= 0:
        return None
    microseconds = value // 10
    try:
        return _FILETIME_EPOCH + timedelta(microseconds=microseconds)
    except OverflowError:
        return None
