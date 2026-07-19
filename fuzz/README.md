# Fuzzing

`targets.py` contains the shared parser target. It intentionally catches only
documented `InvalidWimError` and `UnsupportedFeatureError` outcomes. Any other
exception is a crash worth investigating.

## Portable mutation run

The deterministic runner mutates the tracked WIM fixtures and requires only the
development dependencies:

```bash
python -m fuzz.run_smoke --iterations 25000 --seed 0 --max-size 8192
```

Hypothesis also invokes the same target during the normal test suite.

## Coverage-guided Atheris run

Atheris is installed by the `fuzz` extra on Linux with Python 3.11 or newer:

```bash
python -m pip install -e ".[fuzz]"
python -m fuzz.fuzz_parser --seed-corpus tests/fixtures -atheris_runs=20000 -max_len=8192
```

`--seed-corpus` copies only the tracked WIM seeds to a temporary writable corpus,
so generated inputs do not pollute `tests/fixtures`. Use `-atheris_runs` for a
bounded, graceful CI run. For an exploratory session, omit that option and stop
the process manually. Atheris on macOS requires a non-Apple LLVM/libFuzzer
toolchain, so the portable runner is the default there.

If a crash appears, rerun it with the exact artifact, reduce the input, add the
smallest non-confidential reproducer to a dedicated corpus or regression test,
and record what parser invariant was violated. Do not commit generated crash,
timeout, or large corpus artifacts.
