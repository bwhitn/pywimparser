"""Portable deterministic mutation runner for the shared fuzz target."""

from __future__ import annotations

import argparse
import random
from pathlib import Path

from fuzz.targets import fuzz_one_input


def _mutate(seed: bytes, rng: random.Random, max_size: int) -> bytes:
    data = bytearray(seed[:max_size])
    for _ in range(rng.randint(1, 4)):
        operation = rng.randrange(3)
        if operation == 0 and data:
            index = rng.randrange(len(data))
            data[index] ^= 1 << rng.randrange(8)
        elif operation == 1 and len(data) < max_size:
            index = rng.randrange(len(data) + 1)
            data[index:index] = bytes([rng.randrange(256)])
        elif operation == 2 and data:
            del data[rng.randrange(len(data))]
    return bytes(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-size", type=int, default=8192)
    parser.add_argument(
        "--corpus", type=Path, default=Path("tests/fixtures"), help="Seed directory"
    )
    args = parser.parse_args(argv)

    seeds = [b""]
    if args.corpus.is_dir():
        seeds.extend(path.read_bytes() for path in sorted(args.corpus.glob("*.wim")))

    rng = random.Random(args.seed)
    for seed in seeds:
        fuzz_one_input(seed)
    for _ in range(args.iterations):
        fuzz_one_input(_mutate(rng.choice(seeds), rng, args.max_size))

    print(f"Completed {len(seeds) + args.iterations} fuzz inputs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
