"""Direct ctypes bindings for the libwim C API (read/extract operations)."""

from __future__ import annotations

import atexit
import ctypes
import os
import threading
import uuid
from contextlib import contextmanager, suppress
from ctypes.util import find_library
from dataclasses import dataclass
from pathlib import Path

from ._paths import normalize_archive_path

_WIMLIB_COMPILED_VERSION = "1.14.5"

_WIMLIB_OPEN_FLAG_NONE = 0
_WIMLIB_EXTRACT_FLAG_NONE = 0
_WIMLIB_ITERATE_DIR_TREE_FLAG_RECURSIVE = 0x00000001
_WIMLIB_ITERATE_DIR_TREE_FLAG_CHILDREN = 0x00000002

_WIMLIB_COMPRESSION_TYPE_XPRESS = 1
_WIMLIB_COMPRESSION_TYPE_LZX = 2
_WIMLIB_COMPRESSION_TYPE_LZMS = 3

_WIMLIB_FILE_ATTRIBUTE_DIRECTORY = 0x00000010

_WIMLIB_TCHAR_IS_WIDE = os.name == "nt"
_TCHAR_P = ctypes.c_wchar_p if _WIMLIB_TCHAR_IS_WIDE else ctypes.c_char_p
_WIM_ROOT_PATH = "\\" if _WIMLIB_TCHAR_IS_WIDE else "/"


class _WimLibError(RuntimeError):
    pass


class _WimStruct(ctypes.Structure):
    pass


class _WimlibTimespec(ctypes.Structure):
    _fields_ = [
        ("tv_sec", ctypes.c_long),
        ("tv_nsec", ctypes.c_long),
    ]


class _WimlibObjectId(ctypes.Structure):
    _fields_ = [
        ("object_id", ctypes.c_uint8 * 16),
        ("birth_volume_id", ctypes.c_uint8 * 16),
        ("birth_object_id", ctypes.c_uint8 * 16),
        ("domain_id", ctypes.c_uint8 * 16),
    ]


class _WimlibWimInfo(ctypes.Structure):
    _fields_ = [
        ("guid", ctypes.c_uint8 * 16),
        ("image_count", ctypes.c_uint32),
        ("boot_index", ctypes.c_uint32),
        ("wim_version", ctypes.c_uint32),
        ("chunk_size", ctypes.c_uint32),
        ("part_number", ctypes.c_uint16),
        ("total_parts", ctypes.c_uint16),
        ("compression_type", ctypes.c_int32),
        ("total_bytes", ctypes.c_uint64),
        ("has_integrity_table", ctypes.c_uint32, 1),
        ("opened_from_file", ctypes.c_uint32, 1),
        ("is_readonly", ctypes.c_uint32, 1),
        ("has_rpfix", ctypes.c_uint32, 1),
        ("is_marked_readonly", ctypes.c_uint32, 1),
        ("spanned", ctypes.c_uint32, 1),
        ("write_in_progress", ctypes.c_uint32, 1),
        ("metadata_only", ctypes.c_uint32, 1),
        ("resource_only", ctypes.c_uint32, 1),
        ("pipable", ctypes.c_uint32, 1),
        ("reserved_flags", ctypes.c_uint32, 22),
        ("reserved", ctypes.c_uint32 * 9),
    ]


class _WimlibResourceEntry(ctypes.Structure):
    _fields_ = [
        ("uncompressed_size", ctypes.c_uint64),
        ("compressed_size", ctypes.c_uint64),
        ("offset", ctypes.c_uint64),
        ("sha1_hash", ctypes.c_uint8 * 20),
        ("part_number", ctypes.c_uint32),
        ("reference_count", ctypes.c_uint32),
        ("is_compressed", ctypes.c_uint32, 1),
        ("is_metadata", ctypes.c_uint32, 1),
        ("is_free", ctypes.c_uint32, 1),
        ("is_spanned", ctypes.c_uint32, 1),
        ("is_missing", ctypes.c_uint32, 1),
        ("packed", ctypes.c_uint32, 1),
        ("reserved_flags", ctypes.c_uint32, 26),
        ("raw_resource_offset_in_wim", ctypes.c_uint64),
        ("raw_resource_compressed_size", ctypes.c_uint64),
        ("raw_resource_uncompressed_size", ctypes.c_uint64),
        ("reserved", ctypes.c_uint64 * 1),
    ]


class _WimlibStreamEntry(ctypes.Structure):
    _fields_ = [
        ("stream_name", _TCHAR_P),
        ("resource", _WimlibResourceEntry),
        ("reserved", ctypes.c_uint64 * 4),
    ]


class _WimlibDirEntry(ctypes.Structure):
    _fields_ = [
        ("filename", _TCHAR_P),
        ("dos_name", _TCHAR_P),
        ("full_path", _TCHAR_P),
        ("depth", ctypes.c_size_t),
        ("security_descriptor", ctypes.c_char_p),
        ("security_descriptor_size", ctypes.c_size_t),
        ("attributes", ctypes.c_uint32),
        ("reparse_tag", ctypes.c_uint32),
        ("num_links", ctypes.c_uint32),
        ("num_named_streams", ctypes.c_uint32),
        ("hard_link_group_id", ctypes.c_uint64),
        ("creation_time", _WimlibTimespec),
        ("last_write_time", _WimlibTimespec),
        ("last_access_time", _WimlibTimespec),
        ("unix_uid", ctypes.c_uint32),
        ("unix_gid", ctypes.c_uint32),
        ("unix_mode", ctypes.c_uint32),
        ("unix_rdev", ctypes.c_uint32),
        ("object_id", _WimlibObjectId),
        ("creation_time_high", ctypes.c_int32),
        ("last_write_time_high", ctypes.c_int32),
        ("last_access_time_high", ctypes.c_int32),
        ("reserved2", ctypes.c_int32),
        ("reserved", ctypes.c_uint64 * 4),
    ]


_LookupCb = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(_WimlibResourceEntry), ctypes.c_void_p
)
_DirCb = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(_WimlibDirEntry), ctypes.c_void_p
)


def _decode_tchar(value: str | bytes | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return value.decode("utf-8", errors="surrogateescape")


def _encode_tchar(value: str) -> str | bytes:
    if _WIMLIB_TCHAR_IS_WIDE:
        return value
    return value.encode("utf-8")


def _sha1_hex(raw: ctypes.Array[ctypes.c_uint8]) -> str:
    return bytes(raw).hex()


def _decode_xml_bytes(raw: bytes) -> str | None:
    if not raw:
        return None

    candidates: list[bytes] = [raw]

    trimmed_utf16 = raw
    while len(trimmed_utf16) >= 2 and trimmed_utf16.endswith(b"\x00\x00"):
        trimmed_utf16 = trimmed_utf16[:-2]
    if trimmed_utf16 is not raw:
        candidates.insert(0, trimmed_utf16)

    trimmed_utf8 = raw.rstrip(b"\x00")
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


def _compression_flags(compression_type: int) -> int:
    if compression_type == _WIMLIB_COMPRESSION_TYPE_XPRESS:
        return 0x00000002 | 0x00020000
    if compression_type == _WIMLIB_COMPRESSION_TYPE_LZX:
        return 0x00000002 | 0x00040000
    if compression_type == _WIMLIB_COMPRESSION_TYPE_LZMS:
        return 0x00000002 | 0x00080000
    return 0


def _wim_header_flags(info: _WimlibWimInfo) -> int:
    flags = _compression_flags(info.compression_type)
    if info.spanned:
        flags |= 0x00000008
    if info.resource_only:
        flags |= 0x00000010
    if info.metadata_only:
        flags |= 0x00000020
    if info.has_integrity_table:
        flags |= 0x00000040
    if info.has_rpfix:
        flags |= 0x00000080
    return flags


def _to_unix_timestamp(ts: _WimlibTimespec, high_part: int) -> int:
    if ctypes.sizeof(ctypes.c_long) >= 8:
        return int(ts.tv_sec)
    return ((int(high_part) & 0xFFFFFFFF) << 32) | (int(ts.tv_sec) & 0xFFFFFFFF)


@dataclass(frozen=True)
class _LoadedLib:
    handle: ctypes.CDLL
    path: str


_LOAD_LOCK = threading.Lock()
_LOADED: _LoadedLib | None = None
_INITIALIZED = False


def _free_xml_buffer(ptr: ctypes.c_void_p) -> None:
    if not ptr.value:
        return

    if os.name == "nt":
        for name in ("ucrtbase", "msvcrt"):
            try:
                libc = ctypes.CDLL(name)
                libc.free.argtypes = [ctypes.c_void_p]
                libc.free.restype = None
                libc.free(ptr)
                return
            except OSError:
                continue
            except Exception:  # noqa: BLE001 - never propagate allocator cleanup errors
                return
    else:
        try:
            libc = ctypes.CDLL(None)
            libc.free.argtypes = [ctypes.c_void_p]
            libc.free.restype = None
            libc.free(ptr)
        except Exception:  # noqa: BLE001 - never propagate allocator cleanup errors
            return


def _candidate_library_paths() -> list[str]:
    candidates: list[str] = []

    env_override = os.environ.get("PYWIMPARSER_LIBWIM")
    if env_override:
        candidates.append(env_override)

    prefix_override = os.environ.get("PYWIMPARSER_WIMLIB_PREFIX")
    if prefix_override:
        prefix = Path(prefix_override)
        for name in ("libwim.so", "libwim.so.15", "libwim.dylib", "libwim.dll"):
            candidates.append(str(prefix / "lib" / name))
            candidates.append(str(prefix / "bin" / name))

    project_root = Path(__file__).resolve().parents[2]
    for name in ("libwim.so", "libwim.so.15", "libwim.dylib", "libwim.dll"):
        candidates.append(str(project_root / ".vendor" / "wimlib" / "lib" / name))
        candidates.append(str(project_root / ".vendor" / "wimlib" / "bin" / name))

    found = find_library("wim")
    if found:
        candidates.append(found)

    deduped: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.add(candidate)
            deduped.append(candidate)
    return deduped


def _configure_symbols(lib: ctypes.CDLL) -> None:
    lib.wimlib_global_init.argtypes = [ctypes.c_int]
    lib.wimlib_global_init.restype = ctypes.c_int

    lib.wimlib_global_cleanup.argtypes = []
    lib.wimlib_global_cleanup.restype = None

    lib.wimlib_open_wim.argtypes = [
        _TCHAR_P,
        ctypes.c_int,
        ctypes.POINTER(ctypes.POINTER(_WimStruct)),
    ]
    lib.wimlib_open_wim.restype = ctypes.c_int

    lib.wimlib_free.argtypes = [ctypes.POINTER(_WimStruct)]
    lib.wimlib_free.restype = None

    lib.wimlib_get_error_string.argtypes = [ctypes.c_int]
    lib.wimlib_get_error_string.restype = _TCHAR_P

    lib.wimlib_get_version.argtypes = []
    lib.wimlib_get_version.restype = ctypes.c_uint32

    lib.wimlib_get_version_string.argtypes = []
    lib.wimlib_get_version_string.restype = _TCHAR_P

    lib.wimlib_get_wim_info.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.POINTER(_WimlibWimInfo),
    ]
    lib.wimlib_get_wim_info.restype = ctypes.c_int

    lib.wimlib_get_image_property.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.c_int,
        _TCHAR_P,
    ]
    lib.wimlib_get_image_property.restype = _TCHAR_P

    lib.wimlib_get_xml_data.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.wimlib_get_xml_data.restype = ctypes.c_int

    lib.wimlib_iterate_lookup_table.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.c_int,
        _LookupCb,
        ctypes.c_void_p,
    ]
    lib.wimlib_iterate_lookup_table.restype = ctypes.c_int

    lib.wimlib_iterate_dir_tree.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.c_int,
        _TCHAR_P,
        ctypes.c_int,
        _DirCb,
        ctypes.c_void_p,
    ]
    lib.wimlib_iterate_dir_tree.restype = ctypes.c_int

    lib.wimlib_extract_image.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.c_int,
        _TCHAR_P,
        ctypes.c_int,
    ]
    lib.wimlib_extract_image.restype = ctypes.c_int

    lib.wimlib_extract_paths.argtypes = [
        ctypes.POINTER(_WimStruct),
        ctypes.c_int,
        _TCHAR_P,
        ctypes.POINTER(_TCHAR_P),
        ctypes.c_size_t,
        ctypes.c_int,
    ]
    lib.wimlib_extract_paths.restype = ctypes.c_int


def _load_library() -> _LoadedLib:
    global _LOADED
    with _LOAD_LOCK:
        if _LOADED is not None:
            return _LOADED

        last_error: Exception | None = None
        for candidate in _candidate_library_paths():
            try:
                lib = ctypes.CDLL(candidate)
                _configure_symbols(lib)
                _LOADED = _LoadedLib(handle=lib, path=candidate)
                return _LOADED
            except OSError as exc:
                last_error = exc
            except Exception as exc:  # noqa: BLE001
                last_error = exc

        if last_error is not None:
            raise RuntimeError(
                "Failed to load libwim. Set PYWIMPARSER_LIBWIM or "
                "PYWIMPARSER_WIMLIB_PREFIX after building libwim."
            ) from last_error
        raise RuntimeError("Failed to load libwim")


def _cleanup_global() -> None:
    global _INITIALIZED
    with _LOAD_LOCK:
        if not _INITIALIZED:
            return
        if _LOADED is None:
            return
        with suppress(Exception):
            _LOADED.handle.wimlib_global_cleanup()
        _INITIALIZED = False


atexit.register(_cleanup_global)


def _ensure_initialized(lib: ctypes.CDLL) -> None:
    global _INITIALIZED
    with _LOAD_LOCK:
        if _INITIALIZED:
            return
        code = lib.wimlib_global_init(0)
        if code != 0:
            raise _WimLibError(_error_message(lib, code))
        _INITIALIZED = True


def _error_message(lib: ctypes.CDLL, code: int) -> str:
    text = _decode_tchar(lib.wimlib_get_error_string(code))
    if text:
        return f"{code}: {text}"
    return f"{code}: unknown wimlib error"


def _check(lib: ctypes.CDLL, code: int, operation: str) -> None:
    if code == 0:
        return
    raise _WimLibError(f"{operation} failed: {_error_message(lib, code)}")


def _libwim_version_string(lib: ctypes.CDLL) -> str:
    raw = _decode_tchar(lib.wimlib_get_version_string())
    if raw:
        return raw
    numeric = int(lib.wimlib_get_version())
    major = (numeric >> 20) & 0xFFF
    minor = (numeric >> 10) & 0x3FF
    patch = numeric & 0x3FF
    return f"{major}.{minor}.{patch}" if numeric else _WIMLIB_COMPILED_VERSION


@contextmanager
def _opened_wim(path: str):
    loaded = _load_library()
    lib = loaded.handle
    _ensure_initialized(lib)

    wim = ctypes.POINTER(_WimStruct)()
    _check(
        lib,
        lib.wimlib_open_wim(
            _encode_tchar(path),
            _WIMLIB_OPEN_FLAG_NONE,
            ctypes.byref(wim),
        ),
        "wimlib_open_wim",
    )
    try:
        yield lib, wim
    finally:
        if wim:
            lib.wimlib_free(wim)


def _read_xml(lib: ctypes.CDLL, wim: ctypes.POINTER(_WimStruct)) -> str | None:
    buf = ctypes.c_void_p()
    size = ctypes.c_size_t(0)
    code = lib.wimlib_get_xml_data(wim, ctypes.byref(buf), ctypes.byref(size))
    if code != 0:
        return None
    if not buf.value or size.value == 0:
        return None

    try:
        raw = ctypes.string_at(buf.value, size.value)
    finally:
        _free_xml_buffer(buf)

    return _decode_xml_bytes(raw)


def parse_metadata(path: str) -> dict:
    with _opened_wim(path) as (lib, wim):
        info = _WimlibWimInfo()
        _check(
            lib, lib.wimlib_get_wim_info(wim, ctypes.byref(info)), "wimlib_get_wim_info"
        )

        header = {
            "signature": "MSWIM",
            "header_size": 0,
            "version": int(info.wim_version),
            "flags": _wim_header_flags(info),
            "chunk_size": int(info.chunk_size),
            "guid": str(uuid.UUID(bytes=bytes(info.guid))),
            "part_number": int(info.part_number),
            "total_parts": int(info.total_parts),
            "image_count": int(info.image_count),
            "offset_table": {
                "size_in_wim": 0,
                "offset": 0,
                "uncompressed_size": 0,
                "flags": 0,
            },
            "xml_data": {
                "size_in_wim": 0,
                "offset": 0,
                "uncompressed_size": 0,
                "flags": 0,
            },
            "boot_metadata": {
                "size_in_wim": 0,
                "offset": 0,
                "uncompressed_size": 0,
                "flags": 0,
            },
            "boot_index": int(info.boot_index),
            "integrity_table": {
                "size_in_wim": 0,
                "offset": 0,
                "uncompressed_size": 0,
                "flags": 0,
            },
        }

        def image_property(index: int, name: str) -> str | None:
            value = lib.wimlib_get_image_property(wim, index, _encode_tchar(name))
            return _decode_tchar(value)

        def image_int_property(index: int, name: str) -> int | None:
            raw = image_property(index, name)
            if raw is None:
                return None
            try:
                return int(raw, 0)
            except ValueError:
                return None

        images: list[dict] = []
        for index in range(1, int(info.image_count) + 1):
            name = image_property(index, "NAME")
            description = image_property(index, "DESCRIPTION")
            display_name = image_property(index, "DISPLAYNAME") or name
            display_description = (
                image_property(index, "DISPLAYDESCRIPTION") or description
            )

            images.append(
                {
                    "index": index,
                    "name": name,
                    "description": description,
                    "display_name": display_name,
                    "display_description": display_description,
                    "directory_count": image_int_property(index, "DIRCOUNT"),
                    "file_count": image_int_property(index, "FILECOUNT"),
                    "total_bytes": image_int_property(index, "TOTALBYTES"),
                    "creation_time": None,
                    "last_modification_time": None,
                    "version": image_property(index, "WINDOWS/VERSION/BUILD"),
                    "architecture": image_property(index, "WINDOWS/ARCH"),
                }
            )

        lookup_entries: list[dict] = []
        callback_error: list[str] = []

        @_LookupCb
        def lookup_callback(resource_ptr, _ctx):  # pragma: no cover - ctypes callback
            try:
                resource = resource_ptr.contents
                flags = 0
                if resource.is_free:
                    flags |= 0x01
                if resource.is_metadata:
                    flags |= 0x02
                if resource.is_compressed or resource.packed:
                    flags |= 0x04
                if resource.is_spanned:
                    flags |= 0x08

                lookup_entries.append(
                    {
                        "resource": {
                            "size_in_wim": int(resource.compressed_size),
                            "offset": int(resource.offset),
                            "uncompressed_size": int(resource.uncompressed_size),
                            "flags": flags,
                        },
                        "part_number": int(resource.part_number),
                        "reference_count": int(resource.reference_count),
                        "sha1": _sha1_hex(resource.sha1_hash),
                    }
                )
                return 0
            except Exception as exc:  # noqa: BLE001
                callback_error.append(str(exc))
                return 1

        code = lib.wimlib_iterate_lookup_table(wim, 0, lookup_callback, None)
        if callback_error:
            raise _WimLibError(f"lookup table callback failed: {callback_error[0]}")
        _check(lib, code, "wimlib_iterate_lookup_table")

        return {
            "backend": "libwim-c",
            "wimlib_version": _libwim_version_string(lib),
            "header": header,
            "images": images,
            "lookup_entries": lookup_entries,
            "xml": _read_xml(lib, wim),
        }


def list_entries(path: str, image_index: int = 1) -> list[dict]:
    with _opened_wim(path) as (lib, wim):
        rows: list[dict] = []
        callback_error: list[str] = []

        @_DirCb
        def dir_callback(entry_ptr, _ctx):  # pragma: no cover - ctypes callback
            try:
                entry = entry_ptr.contents
                full_path = _decode_tchar(entry.full_path) or ""
                normalized = normalize_archive_path(full_path)
                if not normalized:
                    return 0

                is_directory = bool(entry.attributes & _WIMLIB_FILE_ATTRIBUTE_DIRECTORY)
                size: int | None = None
                packed_size: int | None = None
                method: str | None = None
                sha1: str | None = None

                if not is_directory:
                    stream_addr = ctypes.addressof(entry) + ctypes.sizeof(
                        _WimlibDirEntry
                    )
                    stream = ctypes.cast(
                        stream_addr, ctypes.POINTER(_WimlibStreamEntry)
                    ).contents
                    size = int(stream.resource.uncompressed_size)
                    packed_size = int(stream.resource.compressed_size)
                    method = (
                        "COMPRESSED"
                        if (stream.resource.is_compressed or stream.resource.packed)
                        else "COPY"
                    )
                    sha1 = _sha1_hex(stream.resource.sha1_hash)

                rows.append(
                    {
                        "path": normalized,
                        "is_directory": is_directory,
                        "size": size,
                        "packed_size": packed_size,
                        "modified_unix": _to_unix_timestamp(
                            entry.last_write_time, entry.last_write_time_high
                        ),
                        "created_unix": _to_unix_timestamp(
                            entry.creation_time, entry.creation_time_high
                        ),
                        "accessed_unix": _to_unix_timestamp(
                            entry.last_access_time, entry.last_access_time_high
                        ),
                        "attributes": f"0x{int(entry.attributes):08x}",
                        "method": method,
                        "sha1": sha1,
                        "links": int(entry.num_links),
                    }
                )
                return 0
            except Exception as exc:  # noqa: BLE001
                callback_error.append(str(exc))
                return 1

        code = lib.wimlib_iterate_dir_tree(
            wim,
            int(image_index),
            _encode_tchar(_WIM_ROOT_PATH),
            _WIMLIB_ITERATE_DIR_TREE_FLAG_RECURSIVE
            | _WIMLIB_ITERATE_DIR_TREE_FLAG_CHILDREN,
            dir_callback,
            None,
        )
        if callback_error:
            raise _WimLibError(
                f"directory iteration callback failed: {callback_error[0]}"
            )
        _check(lib, code, "wimlib_iterate_dir_tree")
        return rows


def extract_all(path: str, destination: str, image_index: int = 1) -> None:
    with _opened_wim(path) as (lib, wim):
        _check(
            lib,
            lib.wimlib_extract_image(
                wim,
                int(image_index),
                _encode_tchar(destination),
                _WIMLIB_EXTRACT_FLAG_NONE,
            ),
            "wimlib_extract_image",
        )


def extract_paths(
    path: str,
    destination: str,
    image_index: int = 1,
    paths: list[str] | tuple[str, ...] = (),
) -> None:
    normalized: list[str] = []
    for item in paths:
        value = normalize_archive_path(item)
        if value:
            normalized.append(f"{_WIM_ROOT_PATH}{value}")
    if not normalized:
        raise _WimLibError("no valid archive paths were provided")

    encoded = [_encode_tchar(item) for item in normalized]
    arr = (_TCHAR_P * len(encoded))(*encoded)

    with _opened_wim(path) as (lib, wim):
        _check(
            lib,
            lib.wimlib_extract_paths(
                wim,
                int(image_index),
                _encode_tchar(destination),
                arr,
                len(encoded),
                _WIMLIB_EXTRACT_FLAG_NONE,
            ),
            "wimlib_extract_paths",
        )


def backend_available() -> bool:
    try:
        loaded = _load_library()
        _ensure_initialized(loaded.handle)
        return True
    except Exception:  # noqa: BLE001
        return False
