# Integrating a workflow

## Record calls

`Recorder.call` is enough to read a run later. The README has an example. In async code use `async with Recorder(...)` and `await recorder.acall(...)`, and wait for all tasks before the recorder closes. `acall` takes async and normal functions.

Arguments and checkpoints must be plain JSON values. Others, such as a date or a dictionary with number keys, are refused with an error, for arguments before the tool runs. A tuple is saved as a list. Your program always gets the tool's answer unchanged, and a copy without secrets is saved. If the answer is not plain JSON, the event is marked `unstored` and the run cannot be replayed.

## Read and compare runs

`blackbox demo` prints a run with its `id`. Use that ID for `RUN_ID`. Every replay and fork is a new run with its own ID.

```bash
blackbox list
blackbox inspect RUN_ID
blackbox replay RUN_ID
blackbox fork RUN_ID --replace-event 3 --response examples/corrected-stock.json
blackbox compare RUN_ID FORK_ID
blackbox export RUN_ID > trace.json
```

Event 3 is the stock answer of the demo. Other runs have their own event numbers. A replay that reaches another decision gets the status `diverged`, not `ok`; with `--check` it also ends with exit code 1. Exit code 2 means that there was no complete replay: the run cannot be replayed, or your code crashed.

## Write a workflow class

Replay needs two things: calls to the outside go through an IO object, and the state is plain JSON.

Implement the `Workflow` protocol from `agent_blackbox.workflow`:

1. Choose a stable `name` and `version`; bump the version when state, call order, or decision semantics change.
2. Return a fresh dictionary from `initial_state()`.
3. In `resume(state, io, recorder)`, validate the state before executing.
4. Before an external response, emit `recorder.emit("checkpoint", "checkpoint-name", state)`.
5. Request external evidence with `io.call("tool.name", **arguments)`.
6. Emit observable decisions using `recorder.emit("decision", "decision-name", result)`.

`src/agent_blackbox/demo.py` is a complete example in about 90 lines: a scripted model, two tools and the agent loop. Its `FirstRun` calls the real functions and records them. During replay the engine substitutes `RecordedIO`, which gives stored answers. Only a fork can also run functions, and only the ones you name.

For another workflow, register its instance in `WORKFLOWS[workflow.name]` before calling `execute(store, run_id)` in the same Python process. Record its initial execution using a Recorder with matching `workflow` and `workflow_version` fields.

The command line does the same with `--workflow module:Class` for `replay`, `fork` and `serve`. It looks in the current folder first, and it makes the object without arguments. This imports and runs your code, so use it only with code you trust.

To replace an answer in an agent loop, name the model function in `live`:

```python
class Buyer:
    name = "buyer"
    version = "1"
    live = {"model": call_model}
```

The key is the name used in `io.call("model", ...)`. Calls before the change use saved answers. After it, a call with new arguments runs only if its name is in `live`; all other new calls are blocked. Leave out every tool that changes something. The list works for `blackbox fork`, for the web page and for `execute`. Python code can pass another list: `execute(store, run_id, (3, {"available": 24}), live={"model": other_model})`.

This was tested with scripted models only, not with a real model.

Tools must take keyword arguments and return JSON-serializable values. Do not put filesystem or network effects directly in `resume`. Do not persist API credentials in checkpoint state. A resumed workflow should copy mutable state before changing it; the engine already deep-copies the selected checkpoint and replayed results.

## Record a real model

Model calls are recorded only with `capture_models=True`. `Recorder.model` takes any function that returns a dictionary. A small adapter for OpenAI is included:

```bash
python -m pip install '.[openai]'
```

```python
import os
from agent_blackbox import Recorder
from agent_blackbox.adapters.openai import respond

with Recorder("model-observation", capture_models=True) as recorder:
    recorder.model(
        "openai.responses",
        respond,
        model=os.environ["BLACKBOX_MODEL"],
        input="Give a one-sentence inventory freshness check.",
    )
```

This needs `OPENAI_API_KEY` and costs money. **It was tested with a fake answer only, not with the real service.** The adapter uses the [Responses API](https://developers.openai.com/api/reference/python/resources/responses/methods/create) with `store=False`. It saves the text, the model name and the token counts, and no reasoning.

## Hide your own secrets

```python
from agent_blackbox import Recorder
from agent_blackbox.recorder import Redactor

with Recorder(
    "private-tool",
    redactor=Redactor(keys=("customer_email",), secrets=("application-specific-secret",)),
) as recorder:
    recorder.call(
        "lookup", lambda customer_email: {"found": True}, customer_email="person@example.com"
    )
```

The original argument still reaches the tool. The saved argument is `[REDACTED]`; this run supports playback only.

A replay or fork hides the same things as the recorded run. The added field names are saved with the run and used again. The secret texts are never saved, so a run recorded with `secrets=` or with your own redactor class needs them again: `execute(store, run_id, redactor=my_redactor)`. Without it, replay and fork stop with an error.
