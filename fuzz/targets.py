"""Shared pure-Python fuzz target used by Atheris and portable smoke tests."""

from __future__ import annotations

from contextlib import suppress

from pywimparser._paths import normalize_archive_path
from pywimparser.exceptions import InvalidWimError, UnsupportedFeatureError
from pywimparser.models import filetime_to_datetime
from pywimparser.parser import (
    _decode_xml_payload,
    _parse_directory_entry,
    _parse_header,
    _parse_images,
    _parse_lookup_entries,
    _split_chunked_resource,
)

_EXPECTED_PARSE_ERRORS = (InvalidWimError, UnsupportedFeatureError)


def fuzz_one_input(data: bytes) -> None:
    """Exercise WIM primitives while allowing only documented parse failures."""

    with suppress(*_EXPECTED_PARSE_ERRORS):
        header = _parse_header(data)
        _parse_lookup_entries(data, header)

    xml_text = _decode_xml_payload(data)
    _parse_images(xml_text)

    if data:
        offset = int.from_bytes(data[:2], "little") % (len(data) + 1)
        with suppress(InvalidWimError):
            _parse_directory_entry(data, offset)

    uncompressed_size = int.from_bytes(data[:4], "little") % (1024 * 1024)
    chunk_size = int.from_bytes(data[4:8], "little") % 65536
    with suppress(InvalidWimError):
        _split_chunked_resource(
            data[8:],
            uncompressed_size=uncompressed_size,
            chunk_size=chunk_size,
        )

    path = data[:256].decode("utf-8", errors="surrogateescape")
    with suppress(InvalidWimError):
        normalize_archive_path(path)

    filetime_to_datetime(int.from_bytes(data[:8], "little"))
