from __future__ import annotations

from fuzz.run_smoke import _mutate
from fuzz.targets import fuzz_one_input
from hypothesis import given, settings
from hypothesis import strategies as st


@given(st.binary(max_size=4096))
@settings(max_examples=500, deadline=None, derandomize=True)
def test_parser_fuzz_target_handles_arbitrary_bytes(data: bytes) -> None:
    fuzz_one_input(data)


def test_mutator_is_deterministic_and_bounded() -> None:
    import random

    first = _mutate(b"seed", random.Random(7), 8)
    second = _mutate(b"seed", random.Random(7), 8)
    assert first == second
    assert len(first) <= 8
