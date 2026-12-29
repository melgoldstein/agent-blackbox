# agent-blackbox

Change one recorded tool answer and see if the decision changes.

For developers of Python agents. It saves the model and tool calls that go through its recorder in a local SQLite file. Then it runs your agent code again from the saved answers, with one replaced.

**Not tested with a real model.** The model below is a fixed script. This tool cannot replay an agent as it is: you must write it as a [workflow class](docs/integration.md).

```console
$ python examples/capture_demo.py
RECORDED RUN
  2 model        recorded {"tool": "stock.lookup", "arguments": {"sku": "PUMP-042"}}
  3 stock.lookup recorded {"sku": "PUMP-042", "available": 0, "age_hours": 48}
  4 model        recorded {"tool": "order.create", "arguments": {"sku": "PUMP-042", "units": 20}}
  5 order.create recorded {"order": "PO-1", "sku": "PUMP-042", "units": 20}
  6 model        recorded {"answer": "I ordered 20 units."}
  7 supply-plan  executed {"units_ordered": 20, "answer": "I ordered 20 units."}
```

One stock answer is replaced, and the agent decides again:

```text
FORK: the answer of event 3 is replaced
  2 model        replayed {"tool": "stock.lookup", "arguments": {"sku": "PUMP-042"}}
  3 stock.lookup replaced {"sku": "PUMP-042", "available": 24, "age_hours": 0}
  4 model        live     {"answer": "24 units are in stock. No order is needed."}
  5 supply-plan  executed {"units_ordered": 0, "answer": "24 units are in stock. No order is needed."}
```

**Measured on 2026-12-28:** recording one call took 11 ms (median of 500 calls, 95% of them 10 to 12 ms). Without recording it took less than 0.001 ms. One Windows PC.

[![CI](https://github.com/melgoldstein/agent-blackbox/actions/workflows/ci.yml/badge.svg)](https://github.com/melgoldstein/agent-blackbox/actions/workflows/ci.yml)
[![Python 3.11 to 3.13](https://img.shields.io/badge/python-3.11_to_3.13-blue)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

## Change the answer yourself

You need Git and Python 3.11, 3.12 or 3.13, but no account and no API key. In a virtual environment:

```bash
git clone https://github.com/melgoldstein/agent-blackbox.git
cd agent-blackbox
python -m pip install .
python examples/capture_demo.py
blackbox demo
blackbox serve
```

Open **http://127.0.0.1:8765**. The box **Replacement JSON** holds the saved stock answer. Change `"available": 0` to `24` and press **Create fork and compare**. The agent orders nothing.

![The end of the comparison on the page. Original: 20 units ordered. Revised: 0 units ordered, because 24 units are in stock.](docs/comparison.jpg)

Now go back to the recorded run and try `5`. The agent wants to order 15 units, and the fork stops with `Blocked`. An order would change something, so a fork never places one unless you name `order.create`. If your agent catches this error and goes on, the fork still ends as an error, not with an invented decision.

## What runs again, and what never does

| | Your agent code | Model and tools |
| --- | --- | --- |
| Look at a run | Does not run | Do not run |
| Replay | Runs from the first saved checkpoint | Do not run. Saved answers only |
| Fork, up to the change | Runs from the last checkpoint before the change | Do not run. Saved answers only |
| Fork, after the change | Runs | The same call gets its saved answer. A new call runs only if your class names it: `live = {"model": call_model}`. Everything else is blocked. Saved answers that are no longer needed are left out |

## Test your agent with a saved run

```bash
blackbox replay RUN_ID --check
python examples/check_recording.py
```

`--check` ends with exit code 1 if your code now reaches another decision, and with 2 if it cannot replay the run, also if your code crashes. The second command does this with the recording in this repository, and CI runs it on every push. It tests the code around the model. It does not notice another model or another first prompt.

## Record your own agent

```python
from agent_blackbox import Recorder


def lookup_inventory(sku: str) -> dict:
    return {"sku": sku, "available": 24, "age_hours": 0}


with Recorder("inventory-investigation") as recorder:
    stock = recorder.call("inventory.lookup", lookup_inventory, sku="PUMP-042")
```

This is enough to read the run later with `blackbox list`, `blackbox inspect RUN_ID` or the web page. For replay and forks, [write a workflow class](docs/integration.md) and name it: `blackbox fork RUN_ID --replace-event 3 --response answer.json --workflow my_agent:Buyer`.

## What a recorded call costs

| 500 calls each | Median | 95% of the calls |
| --- | ---: | ---: |
| Tool without recording | 0.0002 ms | 0.0001 to 0.0003 ms |
| Tool with recording | 10.7 ms | 10.1 to 11.9 ms |

Each call is saved twice, before and after it runs, so a crash is visible later. `python benchmarks/recording.py` ran five times. The table shows the first run. The five medians were 10.5 to 11.4 ms. When other programs kept the same PC busy, they were 12 to 20 ms. [Raw numbers](benchmarks/windows-python312.json).

## What it cannot do

- **Prove a cause.** With a real model, one fork is not proof: the model can answer differently by chance. Every new call can also cost money.
- **Know the world outside.** After the change, a saved answer can be out of date.
- **Find every secret.** Passwords and keys are hidden by name and by known shapes before anything is saved. In source code it hides more than needed. [What it misses](docs/threat-model.md#what-is-hidden-and-what-is-not). A run with a hidden value can be read, but not replayed.
- **Replay a run with a failed call.** If a tool raised an error in the recorded run, the run can be read, but a replay stops there, also if your agent went on.
- **Lock your code in.** Your agent class is normal Python code. It can still open files or websites itself.
- **Work with other people.** The web page has no password and is for your own computer only.
- **Connect to a framework.** There is no LangChain adapter, no streaming and no replay of async agents. The small OpenAI adapter was tested with a fake answer only.

More: [design decisions](docs/design-decisions.md), also about LangGraph's time travel, [architecture](docs/architecture.md), [file format](docs/trace-format.md), [troubleshooting](docs/troubleshooting.md), [changelog](CHANGELOG.md) with the repaired faults.

## Who wrote this, and when

AI tools wrote the code, the tests and this page. The commits from December 2026 name the tool in their last line. The repository holds no record of a line-by-line check by a person.

The repository was created on GitHub on 31 October 2026 at 03:04 UTC. The first commit is dated eight minutes earlier. The five commits of the first version are dated within ten minutes.
