"""Coverage-guided Atheris entry point for WIM parsing primitives."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from fuzz.targets import fuzz_one_input


def _run(fuzzer_args: list[str]) -> None:
    atheris.Setup(fuzzer_args, fuzz_one_input)
    atheris.Fuzz()


def main() -> None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--seed-corpus",
        type=Path,
        help="Copy *.wim seeds from this directory into a temporary writable corpus",
    )
    args, remaining = parser.parse_known_args(sys.argv[1:])
    fuzzer_args = [sys.argv[0], *remaining]

    if args.seed_corpus is None:
        _run(fuzzer_args)
        return
    if not args.seed_corpus.is_dir():
        parser.error(f"seed corpus is not a directory: {args.seed_corpus}")

    with tempfile.TemporaryDirectory(prefix="pywimparser-atheris-") as temp_dir:
        corpus = Path(temp_dir)
        for seed in sorted(args.seed_corpus.glob("*.wim")):
            shutil.copy2(seed, corpus / seed.name)
        _run([fuzzer_args[0], str(corpus), *fuzzer_args[1:]])


if __name__ == "__main__":
    main()
