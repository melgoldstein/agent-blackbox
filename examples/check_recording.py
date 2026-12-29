"""Replay a saved recording. The exit code is 1 if today's code reaches another outcome."""

import subprocess
import sys
import tempfile
from pathlib import Path

from agent_blackbox import Store
from agent_blackbox.schema import Run

recording = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("recorded-run.json")
)
run = Run.model_validate_json(recording.read_text(encoding="utf-8"))
with tempfile.TemporaryDirectory() as directory:
    store = Store(Path(directory) / "traces.sqlite")
    store.save_run(run)
    for event in run.events:
        store.save_event(run.id, event)
    command = [sys.executable, "-m", "agent_blackbox.cli", "--db", str(store.path)]
    result = subprocess.run([*command, "replay", run.id, "--check"], stdout=subprocess.DEVNULL)
if result.returncode == 0:
    print(f"{recording.name}: the replay reached the recorded outcome")
raise SystemExit(result.returncode)
