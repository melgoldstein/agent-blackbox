# Contributing

Start with a reproducible failure, expected behavior, and a minimal trace without secrets. Changes to replay semantics need tests for both accepted and rejected executions. Keep persistence and workflow behavior independent from the UI.

Run these commands before you open a pull request. CI runs them on Linux and Windows with Python 3.11, 3.12 and 3.13:

```bash
python -m pip install -e '.[dev]'
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
python examples/check_recording.py
python -m build
```

The tests check what the server answers, but nothing runs `web/app.js`. After a change there, try the page by hand: record the demo, make a fork, and see that `Blocked` is shown.

Benchmark changes to the recording path with the same workload and disclose the environment. Do not check in real credentials, private traces, or fabricated measurements.

Useful next contributions: branch alignment between unrelated traces, async storage that preserves explicit durability boundaries, and application integrations with narrowly defined replay contracts.
