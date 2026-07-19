from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from pywimparser import InvalidWimError, UnsupportedFeatureError
from pywimparser import parser as parser_module
from pywimparser.models import (
    WimHeader,
    WimImageMetadata,
    WimResourceHeader,
)


def make_header_bytes(
    *,
    header_size: int = 148,
    flags: int = 0,
    chunk_size: int = 32768,
    total_size: int = 148,
) -> bytes:
    data = bytearray(total_size)
    data[:8] = b"MSWIM\x00\x00\x00"
    data[8:12] = header_size.to_bytes(4, "little")
    data[12:16] = (0x010D00).to_bytes(4, "little")
    data[16:20] = flags.to_bytes(4, "little")
    data[20:24] = chunk_size.to_bytes(4, "little")
    data[24:40] = bytes(range(16))
    data[40:42] = (1).to_bytes(2, "little")
    data[42:44] = (1).to_bytes(2, "little")
    data[44:48] = (2).to_bytes(4, "little")
    return bytes(data)


def make_header(**changes: object) -> WimHeader:
    empty = WimResourceHeader(0, 0, 0, 0)
    header = WimHeader(
        signature="MSWIM",
        header_size=148,
        version=0,
        flags=0,
        chunk_size=4,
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
    return replace(header, **changes)


def make_directory_entry(
    name: str,
    *,
    attributes: int = 0,
    subdir_offset: int = 0,
    hash_bytes: bytes = b"h" * 20,
) -> bytes:
    encoded_name = name.encode("utf-16-le")
    length = 0x66 + len(encoded_name)
    data = bytearray(length + 8)
    data[0:8] = length.to_bytes(8, "little")
    data[0x08:0x0C] = attributes.to_bytes(4, "little")
    data[0x10:0x18] = subdir_offset.to_bytes(8, "little")
    data[0x28:0x30] = (10).to_bytes(8, "little")
    data[0x30:0x38] = (20).to_bytes(8, "little")
    data[0x38:0x40] = (30).to_bytes(8, "little")
    data[0x40:0x54] = hash_bytes
    data[0x5C:0x5E] = (1).to_bytes(2, "little")
    data[0x64:0x66] = len(encoded_name).to_bytes(2, "little")
    data[0x66 : 0x66 + len(encoded_name)] = encoded_name
    return bytes(data)


def test_integer_and_alignment_helpers() -> None:
    data = bytes(range(16))
    assert parser_module._u16(data, 1) == 0x0201
    assert parser_module._u32(data, 1) == 0x04030201
    assert parser_module._u64(data, 1) == 0x0807060504030201
    assert parser_module._align_up(9, 8) == 16
    assert parser_module._align_up(9, 0) == 9


def test_parse_header_decodes_fields() -> None:
    header = parser_module._parse_header(
        make_header_bytes(flags=0x00040000, chunk_size=4096)
    )

    assert header.signature == "MSWIM"
    assert header.header_size == 148
    assert header.chunk_size == 4096
    assert header.image_count == 2
    assert header.compression_format == "LZX"
    assert header.guid == "03020100-0504-0706-0809-0a0b0c0d0e0f"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"short", "too small"),
        (b"NOTWIM!!" + bytes(140), "Invalid WIM signature"),
        (make_header_bytes(header_size=147), "smaller"),
        (make_header_bytes(header_size=149), "larger"),
    ],
)
def test_parse_header_rejects_invalid_headers(data: bytes, message: str) -> None:
    with pytest.raises(InvalidWimError, match=message):
        parser_module._parse_header(data)


def test_resource_header_and_slicing() -> None:
    raw = ((0x06 << 56) | 3).to_bytes(8, "little")
    raw += (2).to_bytes(8, "little") + (7).to_bytes(8, "little")
    resource = parser_module._parse_resource_header(raw, 0)

    assert resource == WimResourceHeader(3, 2, 7, 6)
    assert parser_module._slice_resource(b"abcdef", resource, name="test") == b"cde"
    assert (
        parser_module._slice_resource(
            b"abc", WimResourceHeader(0, 999, 0, 0), name="empty"
        )
        == b""
    )
    with pytest.raises(InvalidWimError, match="outside"):
        parser_module._slice_resource(b"abc", WimResourceHeader(4, 1, 4, 0), name="bad")


def test_split_chunked_resource_variants() -> None:
    assert (
        parser_module._split_chunked_resource(b"", uncompressed_size=0, chunk_size=4)
        == []
    )
    assert parser_module._split_chunked_resource(
        b"abc", uncompressed_size=3, chunk_size=0
    ) == [b"abc"]

    payload = (2).to_bytes(4, "little") + (5).to_bytes(4, "little") + b"abcdef"
    assert parser_module._split_chunked_resource(
        payload, uncompressed_size=9, chunk_size=4
    ) == [b"ab", b"cde", b"f"]

    with pytest.raises(InvalidWimError, match="table exceeds"):
        parser_module._split_chunked_resource(b"", uncompressed_size=8, chunk_size=4)
    with pytest.raises(InvalidWimError, match="chunk offsets"):
        parser_module._split_chunked_resource(
            (99).to_bytes(4, "little") + b"data",
            uncompressed_size=8,
            chunk_size=4,
        )


def test_decompress_resource_handles_copy_verbatim_and_unsupported() -> None:
    header = make_header(chunk_size=4)
    plain = WimResourceHeader(3, 0, 3, 0)
    assert (
        parser_module._decompress_resource(
            b"abc", header=header, resource=plain, name="plain"
        )
        == b"abc"
    )

    compressed = WimResourceHeader(12, 0, 8, 4)
    verbatim = (4).to_bytes(4, "little") + b"abcdefgh"
    assert (
        parser_module._decompress_resource(
            verbatim, header=header, resource=compressed, name="verbatim"
        )
        == b"abcdefgh"
    )
    with pytest.raises(UnsupportedFeatureError, match="cannot decompress"):
        parser_module._decompress_resource(
            (2).to_bytes(4, "little") + b"abc",
            header=header,
            resource=replace(compressed, size_in_wim=7),
            name="compressed",
        )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"", None),
        (b"<WIM />\x00", "<WIM />"),
        ("<WIM />".encode("utf-16"), "<WIM />"),
        (b"\xff", None),
    ],
)
def test_decode_xml_payload(payload: bytes, expected: str | None) -> None:
    assert parser_module._decode_xml_payload(payload) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, None), ("", None), ("17", 17), ("0x10", 16), ("bad", None)],
)
def test_parse_optional_int(raw: str | None, expected: int | None) -> None:
    assert parser_module._parse_optional_int(raw) == expected


def test_parse_images_extracts_xml_metadata() -> None:
    xml = """
    <WIM>
      <IMAGE INDEX="1">
        <NAME> Example </NAME>
        <DESCRIPTION>Test image</DESCRIPTION>
        <DIRCOUNT>2</DIRCOUNT>
        <FILECOUNT>3</FILECOUNT>
        <TOTALBYTES>0x10</TOTALBYTES>
        <CREATIONTIME><HIGHPART>0</HIGHPART><LOWPART>10</LOWPART></CREATIONTIME>
        <LASTMODIFICATIONTIME><HIGHPART>bad</HIGHPART><LOWPART>1</LOWPART></LASTMODIFICATIONTIME>
        <WINDOWS edition="test"><LANGUAGE>en</LANGUAGE><LANGUAGE>fr</LANGUAGE></WINDOWS>
      </IMAGE>
      <IMAGE INDEX="bad"><NAME>ignored</NAME></IMAGE>
    </WIM>
    """

    images = parser_module._parse_images(xml)

    assert len(images) == 1
    image = images[0]
    assert image.name == "Example"
    assert image.directory_count == 2
    assert image.file_count == 3
    assert image.total_bytes == 16
    assert image.creation_time == datetime(1601, 1, 1, 0, 0, 0, 1, timezone.utc)
    assert image.last_modification_time is None
    assert image.windows == {
        "@attributes": {"edition": "test"},
        "LANGUAGE": ["en", "fr"],
    }


@pytest.mark.parametrize(
    "xml",
    [
        None,
        "<not-closed>",
        '<!DOCTYPE x [<!ENTITY y "boom">]><WIM>&y;</WIM>',
    ],
)
def test_parse_images_rejects_missing_or_unsafe_xml(xml: str | None) -> None:
    assert parser_module._parse_images(xml) == []


def test_mapping_converters_normalize_native_values() -> None:
    resource = parser_module._resource_from_mapping(
        {"size_in_wim": "1", "offset": "2", "uncompressed_size": "3", "flags": "4"}
    )
    assert resource == WimResourceHeader(1, 2, 3, 4)

    header = parser_module._header_from_mapping({"offset_table": {"size_in_wim": 2}})
    assert header.signature == "MSWIM"
    assert header.offset_table.size_in_wim == 2

    lookup = parser_module._lookup_entry_from_mapping(
        {"part_number": 1, "reference_count": 2, "sha1": "abc"}
    )
    assert lookup.part_number == 1
    assert lookup.reference_count == 2

    entry = parser_module._entry_from_mapping(
        {
            "path": "file",
            "is_directory": False,
            "size": "5",
            "packed_size": "bad",
            "modified_unix": 0,
            "created_unix": "bad",
            "accessed_unix": 1,
            "attributes": " ",
            "method": "COPY",
            "sha1": None,
            "links": "2",
        }
    )
    assert entry.size == 5
    assert entry.packed_size is None
    assert entry.modified == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert entry.created is None
    assert entry.accessed == datetime(1970, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert entry.attributes is None
    assert entry.links == 2

    image = parser_module._image_from_mapping(
        {
            "index": "1",
            "name": " Name ",
            "directory_count": "2",
            "creation_time": 10,
            "version": "1.2",
            "architecture": "x64",
        }
    )
    assert image.name == "Name"
    assert image.directory_count == 2
    assert image.windows == {"version": "1.2", "architecture": "x64"}

    assert parser_module._normalize_optional_str(None) is None
    assert parser_module._normalize_optional_str("  ") is None
    assert parser_module._normalize_optional_int(object()) is None
    assert parser_module._unix_to_datetime(10**30) is None


def image(index: int, **changes: object) -> WimImageMetadata:
    base = WimImageMetadata(
        index=index,
        name=None,
        description=None,
        display_name=None,
        display_description=None,
        directory_count=None,
        file_count=None,
        total_bytes=None,
        creation_time=None,
        last_modification_time=None,
        windows={},
    )
    return replace(base, **changes)


def test_merge_images_handles_empty_new_and_overlapping_images() -> None:
    secondary = [image(1, name="secondary")]
    assert parser_module._merge_images([], secondary) is secondary
    primary = [image(1, description="primary", windows={"primary": True})]
    assert parser_module._merge_images(primary, []) is primary

    merged = parser_module._merge_images(
        primary,
        [
            image(
                1,
                name="secondary",
                directory_count=4,
                windows={"secondary": True},
            ),
            image(2, name="new"),
        ],
    )
    assert [item.index for item in merged] == [1, 2]
    assert merged[0].name == "secondary"
    assert merged[0].description == "primary"
    assert merged[0].directory_count == 4
    assert merged[0].windows == {"secondary": True, "primary": True}


def test_directory_entry_parsing_and_iteration() -> None:
    data = make_directory_entry("hello.txt")
    entry = parser_module._parse_directory_entry(data, 0)

    assert entry.name == "hello.txt"
    assert entry.hash_hex == (b"h" * 20).hex()
    assert entry.stream_count == 1
    assert list(parser_module._iter_directory_entries(data, 0)) == [entry]
    assert parser_module._decode_entry_name(b"\x00\x00") == ""


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "outside"),
        (bytes(8), "cannot be zero"),
        ((8).to_bytes(8, "little") + bytes(100), "too short"),
        ((500).to_bytes(8, "little") + bytes(100), "extends outside"),
    ],
)
def test_directory_entry_rejects_invalid_boundaries(data: bytes, message: str) -> None:
    with pytest.raises(InvalidWimError, match=message):
        parser_module._parse_directory_entry(data, 0)


def test_collect_directory_entries_guards_depth_cycles_and_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(InvalidWimError, match="maximum depth"):
        parser_module._collect_directory_entries(
            b"",
            directory_offset=0,
            parent_path="",
            lookup_by_hash={},
            entries=[],
            files=[],
            visited_dirs=set(),
            depth=parser_module._MAX_DIRECTORY_DEPTH + 1,
        )

    parser_module._collect_directory_entries(
        b"",
        directory_offset=7,
        parent_path="",
        lookup_by_hash={},
        entries=[],
        files=[],
        visited_dirs={7},
    )

    unsafe = parser_module._DirectoryEntry(
        length=100,
        attributes=0,
        subdir_offset=0,
        creation_time_raw=0,
        access_time_raw=0,
        write_time_raw=0,
        hash_hex="0" * 40,
        stream_count=0,
        short_name_length=0,
        file_name_length=4,
        name="../escape",
    )
    monkeypatch.setattr(
        parser_module, "_iter_directory_entries", lambda _data, _offset: iter([unsafe])
    )
    with pytest.raises(InvalidWimError, match="Unsafe archive path"):
        parser_module._collect_directory_entries(
            b"data",
            directory_offset=0,
            parent_path="",
            lookup_by_hash={},
            entries=[],
            files=[],
            visited_dirs=set(),
        )


def test_native_backend_availability_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_module, "_native_backend", None)
    assert not parser_module._native_backend_is_available()

    monkeypatch.setattr(parser_module, "_native_backend", SimpleNamespace())
    assert parser_module._native_backend_is_available()

    def fail() -> bool:
        raise RuntimeError("broken")

    monkeypatch.setattr(
        parser_module, "_native_backend", SimpleNamespace(backend_available=fail)
    )
    assert not parser_module._native_backend_is_available()
