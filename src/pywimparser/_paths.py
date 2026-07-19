"""Internal archive-path validation helpers."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

from .exceptions import ExtractionError, InvalidWimError

_WINDOWS_DEVICE_NAMES = {
    "AUX",
    "CON",
    "NUL",
    "PRN",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def normalize_archive_path(path: str) -> str:
    """Return a safe, relative POSIX-style archive path.

    WIM paths can use either slash style and native libwim paths normally start
    at the archive root. Leading separators are therefore accepted, while
    traversal components, drive-qualified paths, NULs, and empty components
    are rejected.
    """

    if "\x00" in path:
        raise InvalidWimError("Archive paths cannot contain NUL bytes")

    normalized = path.replace("\\", "/").strip("/")
    if not normalized:
        return ""

    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise InvalidWimError(f"Unsafe archive path: {path!r}")
    if PureWindowsPath(normalized).drive:
        raise InvalidWimError(f"Drive-qualified archive path is not allowed: {path!r}")
    for part in parts:
        device_stem = part.rstrip(" .").split(".", 1)[0].upper()
        if (
            ":" in part
            or part.endswith((" ", "."))
            or any(ord(character) < 32 for character in part)
            or device_stem in _WINDOWS_DEVICE_NAMES
        ):
            raise InvalidWimError(f"Windows-unsafe archive path: {path!r}")

    return "/".join(parts)


def safe_output_path(destination: Path, archive_path: str) -> Path:
    """Resolve an archive path below ``destination`` without following symlinks."""

    normalized = normalize_archive_path(archive_path)
    if not normalized:
        raise InvalidWimError("Archive path cannot be empty during extraction")

    destination = destination.resolve()
    candidate = destination
    for part in normalized.split("/"):
        candidate /= part
        if candidate.is_symlink():
            raise ExtractionError(
                f"Refusing to extract through symbolic link: {candidate}"
            )

    resolved_candidate = candidate.resolve(strict=False)
    if not resolved_candidate.is_relative_to(destination):
        raise ExtractionError(
            f"Archive path would escape extraction destination: {archive_path!r}"
        )
    return candidate
