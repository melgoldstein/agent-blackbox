"""Run the main demo through the command line, print it, and save every result as JSON."""

import json
import subprocess
import sys
from pathlib import Path

destination = Path(sys.argv[1] if len(sys.argv) > 1 else ".blackbox/demo")
destination.mkdir(parents=True, exist_ok=True)


def blackbox(*arguments: str) -> dict:
    database = str(destination / "traces.sqlite")
    command = [sys.executable, "-m", "agent_blackbox.cli", "--db", database, *arguments]
    return json.loads(subprocess.check_output(command, text=True))


def show(title: str, run: dict) -> None:
    print(title)
    for event in run["events"]:
        if event["kind"] != "checkpoint":
            result = json.dumps(event["result"])
            print(f"  {event['seq']} {event['name']:<12} {event['origin']:<8} {result}")


recorded = blackbox("demo")
replay = blackbox("replay", recorded["id"], "--check")
lookup = next(event["seq"] for event in recorded["events"] if event["name"] == "stock.lookup")
corrected = Path(__file__).with_name("corrected-stock.json")
fork = blackbox(
    "fork", recorded["id"], "--replace-event", str(lookup), "--response", str(corrected)
)
comparison = blackbox("compare", recorded["id"], fork["id"])
for name, result in (
    ("original", recorded),
    ("replay", replay),
    ("fork", fork),
    ("comparison", comparison),
):
    (destination / f"{name}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
show("RECORDED RUN", recorded)
show(f"\nFORK: the answer of event {lookup} is replaced", fork)
