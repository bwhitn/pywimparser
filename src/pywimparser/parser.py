"""Core WIM parser and extraction implementation."""

from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from ._paths import normalize_archive_path, safe_output_path
from .exceptions import ExtractionError, InvalidWimError, UnsupportedFeatureError
from .models import (
    WimArchiveMetadata,
    WimFileEntry,
    WimHeader,
    WimImageMetadata,
    WimLookupEntry,
    WimResourceHeader,
    filetime_to_datetime,
)

try:  # pragma: no cover - optional native backend presence is environment-dependent
    from . import _libwim as _native_backend
except Exception:  # noqa: BLE001
    _native_backend = None

_WIM_SIGNATURE = b"MSWIM\x00\x00\x00"
_LOOKUP_ENTRY_SIZE = 50
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_MAX_DIRECTORY_DEPTH = 256
_LOGGER = logging.getLogger(__name__)


def _native_backend_is_available() -> bool:
    if _native_backend is None:
        return False
    check = getattr(_native_backend, "backend_available", None)
    if callable(check):
        try:
            return bool(check())
        except Exception:  # noqa: BLE001
            return False
    return True


@dataclass(frozen=True)
class _DirectoryEntry:
    length: int
    attributes: int
    subdir_offset: int
    creation_time_raw: int
    access_time_raw: int
    write_time_raw: int
    hash_hex: str
    stream_count: int
    short_name_length: int
    file_name_length: int
    name: str


@dataclass(frozen=True)
class _ExtractableFile:
    path: str
    hash_hex: str
    lookup: WimLookupEntry


@dataclass(frozen=True)
class _ImageTree:
    entries: list[WimFileEntry]
    files: list[_ExtractableFile]


def _u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "little")


def _u64(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 8], "little")


def _align_up(value: int, alignment: int) -> int:
    if alignment <= 0:
        return value
    return (value + alignment - 1) & ~(alignment - 1)


def _parse_resource_header(data: bytes, offset: int) -> WimResourceHeader:
    return WimResourceHeader.from_size_and_fields(
        size_and_flags=_u64(data, offset),
        offset=_u64(data, offset + 8),
        uncompressed_size=_u64(data, offset + 16),
    )


def _parse_header(data: bytes) -> WimHeader:
    if len(data) < 148:
        raise InvalidWimError("File is too small to contain a valid WIM header")
    if data[:8] != _WIM_SIGNATURE:
        raise InvalidWimError("Invalid WIM signature; expected MSWIM")

    header_size = _u32(data, 8)
    if header_size < 148:
        raise InvalidWimError(
            f"WIM header size ({header_size}) is smaller than the required 148 bytes"
        )
    if header_size > len(data):
        raise InvalidWimError(
            f"WIM header size ({header_size}) is larger than file size ({len(data)})"
        )

    guid_bytes = data[24:40]
    guid = str(uuid.UUID(bytes_le=guid_bytes))

    return WimHeader(
        signature=data[:8].decode("ascii", errors="ignore").rstrip("\x00"),
        header_size=header_size,
        version=_u32(data, 12),
        flags=_u32(data, 16),
        chunk_size=_u32(data, 20),
        guid=guid,
        part_number=_u16(data, 40),
        total_parts=_u16(data, 42),
        image_count=_u32(data, 44),
        offset_table=_parse_resource_header(data, 48),
        xml_data=_parse_resource_header(data, 72),
        boot_metadata=_parse_resource_header(data, 96),
        boot_index=_u32(data, 120),
        integrity_table=_parse_resource_header(data, 124),
    )


def _slice_resource(data: bytes, resource: WimResourceHeader, *, name: str) -> bytes:
    if resource.size_in_wim == 0:
        return b""

    if resource.offset + resource.size_in_wim > len(data):
        raise InvalidWimError(
            f"Resource {name!r} points outside the file: offset={resource.offset}, "
            f"size={resource.size_in_wim}, file={len(data)}"
        )

    return data[resource.offset : resource.offset + resource.size_in_wim]


def _split_chunked_resource(
    payload: bytes,
    *,
    uncompressed_size: int,
    chunk_size: int,
) -> list[bytes]:
    if uncompressed_size <= 0:
        return []

    if chunk_size <= 0:
        chunk_size = 32768

    chunk_count = (uncompressed_size + chunk_size - 1) // chunk_size
    if chunk_count <= 1:
        return [payload]

    entry_size = 8 if uncompressed_size > 0xFFFFFFFF else 4
    table_entries = chunk_count - 1
    table_size = table_entries * entry_size
    if table_size > len(payload):
        raise InvalidWimError("Compressed resource chunk table exceeds payload size")

    compressed_data = payload[table_size:]
    offsets: list[int] = []
    for i in range(table_entries):
        base = i * entry_size
        offset = int.from_bytes(payload[base : base + entry_size], "little")
        offsets.append(offset)

    chunks: list[bytes] = []
    previous = 0
    for index in range(chunk_count):
        next_offset = offsets[index] if index < table_entries else len(compressed_data)
        if next_offset < previous or next_offset > len(compressed_data):
            raise InvalidWimError("Invalid compressed resource chunk offsets")
        chunks.append(compressed_data[previous:next_offset])
        previous = next_offset

    return chunks


def _decompress_resource(
    payload: bytes,
    *,
    header: WimHeader,
    resource: WimResourceHeader,
    name: str,
) -> bytes:
    if not resource.is_compressed:
        return payload

    expected_size = resource.uncompressed_size
    if expected_size in (0, len(payload)):
        return payload

    chunk_size = header.chunk_size or 32768
    compression = header.compression_format
    chunks = _split_chunked_resource(
        payload,
        uncompressed_size=expected_size,
        chunk_size=chunk_size,
    )

    # The direct libwim backend handles compressed extraction/listing.
    # The pure-Python fallback only supports verbatim chunks in resources
    # marked compressed.
    all_verbatim = True
    for index, chunk in enumerate(chunks):
        expected_chunk_size = min(chunk_size, expected_size - (index * chunk_size))
        if len(chunk) != expected_chunk_size:
            all_verbatim = False
            break
    if all_verbatim:
        output = b"".join(chunks)
        if len(output) == expected_size:
            return output

    raise UnsupportedFeatureError(
        f"Compressed resource {name!r} uses {compression}, and the pure-Python "
        "fallback cannot decompress it. Use libwim native backend for this file."
    )


def _read_resource_payload(
    data: bytes,
    *,
    header: WimHeader,
    resource: WimResourceHeader,
    name: str,
) -> bytes:
    payload = _slice_resource(data, resource, name=name)
    return _decompress_resource(payload, header=header, resource=resource, name=name)


def _decode_xml_payload(payload: bytes) -> str | None:
    if not payload:
        return None

    candidates: list[bytes] = [payload]

    trimmed_utf16 = payload
    while len(trimmed_utf16) >= 2 and trimmed_utf16.endswith(b"\x00\x00"):
        trimmed_utf16 = trimmed_utf16[:-2]
    if trimmed_utf16 is not payload:
        candidates.insert(0, trimmed_utf16)

    trimmed_utf8 = payload.rstrip(b"\x00")
    if trimmed_utf8 and trimmed_utf8 not in candidates:
        candidates.append(trimmed_utf8)

    for blob in candidates:
        encodings = (
            ("utf-16", "utf-16-le", "utf-8")
            if blob.startswith((b"\xff\xfe", b"\xfe\xff"))
            or blob[:8].count(b"\x00") >= 2
            else ("utf-8", "utf-16", "utf-16-le")
        )
        for encoding in encodings:
            try:
                text = blob.decode(encoding).strip().rstrip("\x00").strip()
            except UnicodeDecodeError:
                continue
            if text:
                return text
    return None


def _parse_optional_int(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return int(raw, 0)
    except ValueError:
        return None


def _find_text(parent: Any, tag: str) -> str | None:
    child = parent.find(tag)
    if child is None or child.text is None:
        return None
    value = child.text.strip()
    return value or None


def _parse_filetime(node: Any | None) -> datetime | None:
    if node is None:
        return None
    high = _parse_optional_int(_find_text(node, "HIGHPART"))
    low = _parse_optional_int(_find_text(node, "LOWPART"))
    if high is None or low is None:
        return None
    return filetime_to_datetime((high << 32) | low)


def _element_to_mapping(element: Any) -> Any:
    children = list(element)
    text = (element.text or "").strip()

    if not children and not element.attrib:
        return text

    result: dict[str, Any] = {}
    if element.attrib:
        result["@attributes"] = dict(element.attrib)

    for child in children:
        child_value = _element_to_mapping(child)
        if child.tag in result:
            existing = result[child.tag]
            if isinstance(existing, list):
                existing.append(child_value)
            else:
                result[child.tag] = [existing, child_value]
        else:
            result[child.tag] = child_value

    if text:
        result["#text"] = text

    return result


def _parse_images(xml_text: str | None) -> list[WimImageMetadata]:
    if not xml_text:
        return []
    try:
        root = DefusedET.fromstring(xml_text, forbid_dtd=True)
    except (DefusedET.ParseError, DefusedXmlException):
        return []

    images: list[WimImageMetadata] = []
    for image_node in root.findall("IMAGE"):
        index = _parse_optional_int(image_node.attrib.get("INDEX"))
        if index is None:
            continue

        windows_node = image_node.find("WINDOWS")
        windows: dict[str, Any] = {}
        if windows_node is not None:
            mapped = _element_to_mapping(windows_node)
            if isinstance(mapped, dict):
                windows = mapped

        images.append(
            WimImageMetadata(
                index=index,
                name=_find_text(image_node, "NAME"),
                description=_find_text(image_node, "DESCRIPTION"),
                display_name=_find_text(image_node, "DISPLAYNAME"),
                display_description=_find_text(image_node, "DISPLAYDESCRIPTION"),
                directory_count=_parse_optional_int(_find_text(image_node, "DIRCOUNT")),
                file_count=_parse_optional_int(_find_text(image_node, "FILECOUNT")),
                total_bytes=_parse_optional_int(_find_text(image_node, "TOTALBYTES")),
                creation_time=_parse_filetime(image_node.find("CREATIONTIME")),
                last_modification_time=_parse_filetime(
                    image_node.find("LASTMODIFICATIONTIME")
                ),
                windows=windows,
            )
        )

    return images


def _parse_lookup_entries(data: bytes, header: WimHeader) -> list[WimLookupEntry]:
    if header.offset_table.size_in_wim == 0:
        return []

    try:
        payload = _read_resource_payload(
            data,
            header=header,
            resource=header.offset_table,
            name="offset_table",
        )
    except UnsupportedFeatureError:
        return []

    count = len(payload) // _LOOKUP_ENTRY_SIZE
    if len(payload) % _LOOKUP_ENTRY_SIZE:
        raise InvalidWimError("WIM lookup table contains a truncated entry")
    entries: list[WimLookupEntry] = []

    for idx in range(count):
        chunk_start = idx * _LOOKUP_ENTRY_SIZE
        chunk = payload[chunk_start : chunk_start + _LOOKUP_ENTRY_SIZE]

        resource = _parse_resource_header(chunk, 0)
        part_number = int.from_bytes(chunk[24:26], "little")
        reference_count = int.from_bytes(chunk[26:30], "little")
        sha1 = chunk[30:50].hex()

        entries.append(
            WimLookupEntry(
                resource=resource,
                part_number=part_number,
                reference_count=reference_count,
                sha1=sha1,
            )
        )

    return entries


def _resource_from_mapping(mapping: dict[str, Any]) -> WimResourceHeader:
    return WimResourceHeader(
        size_in_wim=int(mapping.get("size_in_wim", 0)),
        offset=int(mapping.get("offset", 0)),
        uncompressed_size=int(mapping.get("uncompressed_size", 0)),
        flags=int(mapping.get("flags", 0)),
    )


def _header_from_mapping(mapping: dict[str, Any]) -> WimHeader:
    return WimHeader(
        signature=str(mapping.get("signature", "MSWIM")),
        header_size=int(mapping.get("header_size", 0)),
        version=int(mapping.get("version", 0)),
        flags=int(mapping.get("flags", 0)),
        chunk_size=int(mapping.get("chunk_size", 0)),
        guid=str(mapping.get("guid", "")),
        part_number=int(mapping.get("part_number", 0)),
        total_parts=int(mapping.get("total_parts", 0)),
        image_count=int(mapping.get("image_count", 0)),
        offset_table=_resource_from_mapping(mapping.get("offset_table", {})),
        xml_data=_resource_from_mapping(mapping.get("xml_data", {})),
        boot_metadata=_resource_from_mapping(mapping.get("boot_metadata", {})),
        boot_index=int(mapping.get("boot_index", 0)),
        integrity_table=_resource_from_mapping(mapping.get("integrity_table", {})),
    )


def _normalize_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _unix_to_datetime(value: Any) -> datetime | None:
    raw = _normalize_optional_int(value)
    if raw is None:
        return None
    try:
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _lookup_entry_from_mapping(mapping: dict[str, Any]) -> WimLookupEntry:
    return WimLookupEntry(
        resource=_resource_from_mapping(mapping.get("resource", {})),
        part_number=int(mapping.get("part_number", 0)),
        reference_count=int(mapping.get("reference_count", 0)),
        sha1=str(mapping.get("sha1", "")),
    )


def _entry_from_mapping(mapping: dict[str, Any]) -> WimFileEntry:
    return WimFileEntry(
        path=str(mapping.get("path", "")),
        is_directory=bool(mapping.get("is_directory", False)),
        size=_normalize_optional_int(mapping.get("size")),
        packed_size=_normalize_optional_int(mapping.get("packed_size")),
        modified=_unix_to_datetime(mapping.get("modified_unix")),
        created=_unix_to_datetime(mapping.get("created_unix")),
        accessed=_unix_to_datetime(mapping.get("accessed_unix")),
        attributes=_normalize_optional_str(mapping.get("attributes")),
        method=_normalize_optional_str(mapping.get("method")),
        sha1=_normalize_optional_str(mapping.get("sha1")),
        links=_normalize_optional_int(mapping.get("links")),
    )


def _image_from_mapping(mapping: dict[str, Any]) -> WimImageMetadata:
    windows: dict[str, Any] = {}
    version = _normalize_optional_str(mapping.get("version"))
    architecture = _normalize_optional_str(mapping.get("architecture"))
    if version is not None:
        windows["version"] = version
    if architecture is not None:
        windows["architecture"] = architecture

    return WimImageMetadata(
        index=int(mapping.get("index", 0)),
        name=_normalize_optional_str(mapping.get("name")),
        description=_normalize_optional_str(mapping.get("description")),
        display_name=_normalize_optional_str(mapping.get("display_name")),
        display_description=_normalize_optional_str(mapping.get("display_description")),
        directory_count=_normalize_optional_int(mapping.get("directory_count")),
        file_count=_normalize_optional_int(mapping.get("file_count")),
        total_bytes=_normalize_optional_int(mapping.get("total_bytes")),
        creation_time=filetime_to_datetime(
            _normalize_optional_int(mapping.get("creation_time")) or 0
        ),
        last_modification_time=filetime_to_datetime(
            _normalize_optional_int(mapping.get("last_modification_time")) or 0
        ),
        windows=windows,
    )


def _merge_images(
    primary_images: list[WimImageMetadata],
    secondary_images: list[WimImageMetadata],
) -> list[WimImageMetadata]:
    if not primary_images:
        return secondary_images
    if not secondary_images:
        return primary_images

    merged_by_index: dict[int, WimImageMetadata] = {
        img.index: img for img in primary_images
    }
    order = [img.index for img in primary_images]

    for secondary in secondary_images:
        primary = merged_by_index.get(secondary.index)
        if primary is None:
            merged_by_index[secondary.index] = secondary
            order.append(secondary.index)
            continue

        merged_by_index[secondary.index] = WimImageMetadata(
            index=primary.index,
            name=primary.name or secondary.name,
            description=primary.description or secondary.description,
            display_name=primary.display_name or secondary.display_name,
            display_description=(
                primary.display_description or secondary.display_description
            ),
            directory_count=(
                primary.directory_count
                if primary.directory_count is not None
                else secondary.directory_count
            ),
            file_count=(
                primary.file_count
                if primary.file_count is not None
                else secondary.file_count
            ),
            total_bytes=(
                primary.total_bytes
                if primary.total_bytes is not None
                else secondary.total_bytes
            ),
            creation_time=primary.creation_time or secondary.creation_time,
            last_modification_time=(
                primary.last_modification_time or secondary.last_modification_time
            ),
            windows={**secondary.windows, **primary.windows},
        )

    return [merged_by_index[index] for index in order]


def _decode_entry_name(raw: bytes) -> str:
    normalized = raw
    while normalized.endswith(b"\x00\x00"):
        normalized = normalized[:-2]
    if not normalized:
        return ""
    return normalized.decode("utf-16-le", errors="replace")


def _parse_directory_entry(data: bytes, offset: int) -> _DirectoryEntry:
    if offset + 8 > len(data):
        raise InvalidWimError("Directory entry offset is outside metadata resource")

    length = _u64(data, offset)
    if length == 0:
        raise InvalidWimError("Directory entry length cannot be zero")
    if offset + length > len(data):
        raise InvalidWimError("Directory entry extends outside metadata resource")
    if length < 0x66:
        raise InvalidWimError("Directory entry is too short")

    stream_count = _u16(data, offset + 0x5C)
    short_name_length = _u16(data, offset + 0x5E)
    file_name_length = _u16(data, offset + 0x64)
    file_name_offset = offset + 0x66

    # Fallback for older/newer variants where the filename length field is
    # located at 0x60 and the name starts at 0x62.
    if file_name_offset + file_name_length > offset + length:
        file_name_length = _u16(data, offset + 0x60)
        file_name_offset = offset + 0x62

    if file_name_offset + file_name_length > offset + length:
        raise InvalidWimError("Directory entry filename extends past entry boundary")

    name_raw = data[file_name_offset : file_name_offset + file_name_length]

    return _DirectoryEntry(
        length=length,
        attributes=_u32(data, offset + 0x08),
        subdir_offset=_u64(data, offset + 0x10),
        creation_time_raw=_u64(data, offset + 0x28),
        access_time_raw=_u64(data, offset + 0x30),
        write_time_raw=_u64(data, offset + 0x38),
        hash_hex=data[offset + 0x40 : offset + 0x54].hex(),
        stream_count=stream_count,
        short_name_length=short_name_length,
        file_name_length=file_name_length,
        name=_decode_entry_name(name_raw),
    )


def _iter_directory_entries(data: bytes, directory_offset: int):
    cursor = directory_offset
    while True:
        if cursor + 8 > len(data):
            raise InvalidWimError("Directory list exceeds metadata bounds")

        marker = _u64(data, cursor)
        if marker == 0:
            return

        entry = _parse_directory_entry(data, cursor)
        yield entry
        cursor += entry.length


def _collect_directory_entries(
    data: bytes,
    *,
    directory_offset: int,
    parent_path: str,
    lookup_by_hash: dict[str, WimLookupEntry],
    entries: list[WimFileEntry],
    files: list[_ExtractableFile],
    visited_dirs: set[int],
    depth: int = 0,
) -> None:
    if depth > _MAX_DIRECTORY_DEPTH:
        raise InvalidWimError(
            f"Directory tree exceeds maximum depth of {_MAX_DIRECTORY_DEPTH}"
        )
    if directory_offset in visited_dirs:
        return
    visited_dirs.add(directory_offset)

    for dir_entry in _iter_directory_entries(data, directory_offset):
        if not dir_entry.name:
            continue

        untrusted_path = (
            f"{parent_path}/{dir_entry.name}" if parent_path else dir_entry.name
        )
        rel_path = normalize_archive_path(untrusted_path)
        is_directory = bool(dir_entry.attributes & _FILE_ATTRIBUTE_DIRECTORY)

        lookup_entry = lookup_by_hash.get(dir_entry.hash_hex)
        size = (
            lookup_entry.resource.uncompressed_size
            if (lookup_entry is not None and not is_directory)
            else None
        )
        packed_size = (
            lookup_entry.resource.size_in_wim
            if (lookup_entry is not None and not is_directory)
            else None
        )

        entries.append(
            WimFileEntry(
                path=rel_path,
                is_directory=is_directory,
                size=size,
                packed_size=packed_size,
                modified=filetime_to_datetime(dir_entry.write_time_raw),
                created=filetime_to_datetime(dir_entry.creation_time_raw),
                accessed=filetime_to_datetime(dir_entry.access_time_raw),
                attributes=f"0x{dir_entry.attributes:08x}",
                method=(
                    "COMPRESSED"
                    if (
                        lookup_entry is not None and lookup_entry.resource.is_compressed
                    )
                    else "COPY"
                )
                if not is_directory
                else None,
                sha1=dir_entry.hash_hex if not is_directory else None,
                links=None,
            )
        )

        if is_directory:
            if dir_entry.subdir_offset:
                _collect_directory_entries(
                    data,
                    directory_offset=dir_entry.subdir_offset,
                    parent_path=rel_path,
                    lookup_by_hash=lookup_by_hash,
                    entries=entries,
                    files=files,
                    visited_dirs=visited_dirs,
                    depth=depth + 1,
                )
        elif lookup_entry is not None:
            files.append(
                _ExtractableFile(
                    path=rel_path,
                    hash_hex=dir_entry.hash_hex,
                    lookup=lookup_entry,
                )
            )


class WimParser:
    """Parse WIM metadata and extract archive contents without external tools."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._metadata: WimArchiveMetadata | None = None
        self._parse_backend: str | None = None
        self._raw_data: bytes | None = None
        self._image_trees: dict[int, _ImageTree] = {}

    @property
    def extraction_available(self) -> bool:
        """Return ``True`` because extraction is implemented natively."""

        return True

    @property
    def rust_backend_available(self) -> bool:
        """Backward-compat alias for native backend availability."""

        return _native_backend_is_available()

    @property
    def native_backend_available(self) -> bool:
        """Return ``True`` when the native libwim backend is usable."""

        return _native_backend_is_available()

    @property
    def parse_backend(self) -> str | None:
        """Return the backend used by the last :meth:`parse` call."""

        return self._parse_backend

    def parse(self, *, force_reload: bool = False) -> WimArchiveMetadata:
        """Parse and return archive-level metadata."""

        if self._metadata is not None and not force_reload:
            return self._metadata

        data = self.path.read_bytes()
        self._raw_data = data
        self._image_trees.clear()

        if _native_backend_is_available():
            try:
                native_metadata = _native_backend.parse_metadata(str(self.path))
                if isinstance(native_metadata, dict) and isinstance(
                    native_metadata.get("header"), dict
                ):
                    # Prefer the on-disk header parse so we preserve full
                    # resource descriptor offsets/flags when available.
                    try:
                        header = _parse_header(data)
                    except InvalidWimError:
                        header = _header_from_mapping(native_metadata["header"])
                    native_images_raw = native_metadata.get("images")
                    native_images = (
                        [
                            _image_from_mapping(item)
                            for item in native_images_raw
                            if isinstance(item, dict)
                        ]
                        if isinstance(native_images_raw, list)
                        else []
                    )

                    native_lookup_raw = native_metadata.get("lookup_entries")
                    native_lookup = (
                        [
                            _lookup_entry_from_mapping(item)
                            for item in native_lookup_raw
                            if isinstance(item, dict)
                        ]
                        if isinstance(native_lookup_raw, list)
                        else []
                    )

                    xml_text_raw = native_metadata.get("xml")
                    xml_text = (
                        str(xml_text_raw) if isinstance(xml_text_raw, str) else None
                    )
                    xml_images = _parse_images(xml_text)
                    images = _merge_images(native_images, xml_images)

                    backend = _normalize_optional_str(native_metadata.get("backend"))
                    self._parse_backend = backend or "libwim-c"
                    self._metadata = WimArchiveMetadata(
                        path=self.path,
                        header=header,
                        xml=xml_text,
                        images=images,
                        lookup_entries=native_lookup,
                    )
                    return self._metadata
            except Exception:  # noqa: BLE001
                _LOGGER.debug(
                    "Native metadata parsing failed; using Python fallback",
                    exc_info=True,
                )

        header = _parse_header(data)
        self._parse_backend = "python"

        lookup_entries = _parse_lookup_entries(data, header)

        xml_text: str | None = None
        if header.xml_data.size_in_wim:
            try:
                xml_payload = _read_resource_payload(
                    data,
                    header=header,
                    resource=header.xml_data,
                    name="xml_data",
                )
                xml_text = _decode_xml_payload(xml_payload)
            except UnsupportedFeatureError:
                xml_text = None

        xml_images = _parse_images(xml_text)

        self._metadata = WimArchiveMetadata(
            path=self.path,
            header=header,
            xml=xml_text,
            images=xml_images,
            lookup_entries=lookup_entries,
        )
        return self._metadata

    def _build_image_tree(self, image_index: int = 1) -> _ImageTree:
        if image_index in self._image_trees:
            return self._image_trees[image_index]

        metadata = self.parse()
        if self._raw_data is None:
            raise InvalidWimError("Internal parser state missing WIM data")

        metadata_resources = [
            entry.resource
            for entry in metadata.lookup_entries
            if entry.resource.is_metadata
        ]
        if not metadata_resources:
            raise InvalidWimError("No metadata resources found in WIM lookup table")
        if image_index < 1 or image_index > len(metadata_resources):
            raise InvalidWimError(
                f"Requested image index {image_index} is out of range "
                f"(1..{len(metadata_resources)})"
            )

        metadata_resource = metadata_resources[image_index - 1]
        metadata_payload = _read_resource_payload(
            self._raw_data,
            header=metadata.header,
            resource=metadata_resource,
            name=f"image_metadata[{image_index}]",
        )

        if len(metadata_payload) < 8:
            raise InvalidWimError("Image metadata resource is too short")

        security_total_length = _u32(metadata_payload, 0)
        root_offset = _align_up(security_total_length, 8)
        root_entry = _parse_directory_entry(metadata_payload, root_offset)

        lookup_by_hash = {entry.sha1: entry for entry in metadata.lookup_entries}
        entries: list[WimFileEntry] = []
        files: list[_ExtractableFile] = []
        visited_dirs: set[int] = set()

        if root_entry.subdir_offset:
            _collect_directory_entries(
                metadata_payload,
                directory_offset=root_entry.subdir_offset,
                parent_path="",
                lookup_by_hash=lookup_by_hash,
                entries=entries,
                files=files,
                visited_dirs=visited_dirs,
            )

        tree = _ImageTree(entries=entries, files=files)
        self._image_trees[image_index] = tree
        return tree

    @property
    def header(self) -> WimHeader:
        """Shortcut to parsed WIM header metadata."""

        return self.parse().header

    @property
    def images(self) -> list[WimImageMetadata]:
        """Shortcut to parsed image metadata."""

        return self.parse().images

    @property
    def lookup_entries(self) -> list[WimLookupEntry]:
        """Shortcut to parsed lookup table entries."""

        return self.parse().lookup_entries

    def list_entries(self, *, image_index: int = 1) -> list[WimFileEntry]:
        """List filesystem entries contained in an image inside the WIM archive."""

        if _native_backend_is_available():
            try:
                listed = _native_backend.list_entries(str(self.path), image_index)
                if isinstance(listed, list):
                    return [
                        _entry_from_mapping(item)
                        for item in listed
                        if isinstance(item, dict)
                    ]
            except Exception:  # noqa: BLE001
                _LOGGER.debug(
                    "Native directory listing failed; using Python fallback",
                    exc_info=True,
                )

        return list(self._build_image_tree(image_index=image_index).entries)

    def _write_files(
        self,
        destination: str | Path,
        *,
        files: list[_ExtractableFile],
        directories: list[str],
    ) -> None:
        metadata = self.parse()
        if self._raw_data is None:
            raise InvalidWimError("Internal parser state missing WIM data")

        destination_path = Path(destination)
        destination_path.mkdir(parents=True, exist_ok=True)
        destination_path = destination_path.resolve()

        for directory in directories:
            safe_output_path(destination_path, directory).mkdir(
                parents=True, exist_ok=True
            )

        for file_ref in files:
            payload = _read_resource_payload(
                self._raw_data,
                header=metadata.header,
                resource=file_ref.lookup.resource,
                name=f"file:{file_ref.path}",
            )
            expected_hash = file_ref.hash_hex.lower()
            if expected_hash and expected_hash != ("0" * 40):
                actual_hash = hashlib.sha1(payload, usedforsecurity=False).hexdigest()
                if not hmac.compare_digest(actual_hash, expected_hash):
                    raise InvalidWimError(
                        f"Resource hash mismatch for archive path: {file_ref.path}"
                    )

            output_path = safe_output_path(destination_path, file_ref.path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(payload)

    def extract_all(self, destination: str | Path, *, image_index: int = 1) -> None:
        """Extract all files from an image to ``destination``."""

        if _native_backend_is_available():
            destination_path = Path(destination)
            destination_path.mkdir(parents=True, exist_ok=True)
            try:
                _native_backend.extract_all(
                    str(self.path),
                    str(destination_path),
                    image_index,
                )
                return
            except Exception as exc:
                raise ExtractionError("Native libwim extraction failed") from exc

        tree = self._build_image_tree(image_index=image_index)
        directories = [entry.path for entry in tree.entries if entry.is_directory]
        self._write_files(destination, files=tree.files, directories=directories)

    def extract(
        self,
        paths: list[str],
        destination: str | Path,
        *,
        image_index: int = 1,
    ) -> None:
        """Extract selected archive paths from an image to ``destination``."""

        if not paths:
            raise InvalidWimError(
                "No archive paths were provided; use extract_all() explicitly"
            )

        requested = [normalize_archive_path(path) for path in paths if path.strip()]
        if not requested:
            raise InvalidWimError("No valid archive paths were provided for extraction")

        destination_path = Path(destination)
        destination_path.mkdir(parents=True, exist_ok=True)

        if _native_backend_is_available():
            try:
                _native_backend.extract_paths(
                    str(self.path),
                    str(destination_path),
                    image_index,
                    requested,
                )
                return
            except Exception as exc:
                raise ExtractionError("Native libwim extraction failed") from exc

        tree = self._build_image_tree(image_index=image_index)

        selected_files_by_path: dict[str, _ExtractableFile] = {}
        selected_directories: set[str] = set()

        for request_path in requested:
            prefix = f"{request_path}/"

            matched = False
            for entry in tree.entries:
                if entry.path == request_path or entry.path.startswith(prefix):
                    matched = True
                    if entry.is_directory:
                        selected_directories.add(entry.path)

            for file_ref in tree.files:
                if file_ref.path == request_path or file_ref.path.startswith(prefix):
                    matched = True
                    selected_files_by_path[file_ref.path] = file_ref

            if not matched:
                raise InvalidWimError(f"Path not found in WIM image: {request_path}")

        self._write_files(
            destination,
            files=list(selected_files_by_path.values()),
            directories=sorted(selected_directories),
        )
