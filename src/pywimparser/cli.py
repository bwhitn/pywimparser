"""Command-line interface for pywimparser."""

from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from .exceptions import WimParserError
from .parser import WimParser


def _to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _to_jsonable(asdict(value))
    if isinstance(value, dict):
        return {k: _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _cmd_info(args: argparse.Namespace) -> int:
    parser = WimParser(args.wim)
    metadata = parser.parse()
    payload = _to_jsonable(metadata)
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    parser = WimParser(args.wim)
    entries = parser.list_entries(image_index=args.image)

    for entry in entries:
        kind = "dir" if entry.is_directory else "file"
        size = "" if entry.size is None else str(entry.size)
        print(f"{kind}\t{size}\t{entry.path}")
    return 0


def _cmd_extract(args: argparse.Namespace) -> int:
    parser = WimParser(args.wim)
    if args.path:
        parser.extract(args.path, args.destination, image_index=args.image)
    else:
        parser.extract_all(args.destination, image_index=args.image)
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Parse and extract Microsoft WIM archives")

    sub = ap.add_subparsers(dest="command", required=True)

    info = sub.add_parser("info", help="Print parsed archive metadata as JSON")
    info.add_argument("wim", help="Path to .wim file")
    info.set_defaults(func=_cmd_info)

    list_cmd = sub.add_parser("list", help="List entries inside the WIM")
    list_cmd.add_argument("wim", help="Path to .wim file")
    list_cmd.add_argument(
        "--image",
        type=int,
        default=1,
        help="1-based image index inside the WIM (default: 1)",
    )
    list_cmd.set_defaults(func=_cmd_list)

    extract = sub.add_parser("extract", help="Extract files from the WIM")
    extract.add_argument("wim", help="Path to .wim file")
    extract.add_argument(
        "destination",
        help="Directory where extracted files should be written",
    )
    extract.add_argument(
        "--path",
        action="append",
        help="Specific path to extract. Can be provided multiple times.",
    )
    extract.add_argument(
        "--image",
        type=int,
        default=1,
        help="1-based image index inside the WIM (default: 1)",
    )
    extract.set_defaults(func=_cmd_extract)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_arg_parser()
    args = ap.parse_args(argv)

    try:
        return args.func(args)
    except WimParserError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
