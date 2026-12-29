import json
import os
import sys
from collections.abc import Callable
from copy import deepcopy
from importlib import import_module
from itertools import zip_longest
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .demo import BuyingAgent
from .recorder import Recorder, Redactor
from .schema import BlackboxError, Event, Run
from .store import Store


class Workflow(Protocol):
    """May also have `live`: the functions that a fork may run after the change, by call name."""

    name: str
    version: str

    def initial_state(self) -> dict: ...
    def resume(self, state: dict, io: "RecordedIO", recorder: Recorder) -> None: ...


class Stock(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sku: str
    available: int = Field(ge=0)
    age_hours: int = Field(ge=0)


def same_json(left: Any, right: Any) -> bool:
    """Compare as JSON text, because in Python 1 == True and 1 == 1.0."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


class RecordedIO:
    """Gives saved answers. Runs a function only after a change, and only if it is in `live`."""

    def __init__(
        self,
        recorder: Recorder,
        events: list[Event],
        replacement: tuple[int, Any] | None = None,
        live: dict[str, Callable[..., Any]] | None = None,
    ) -> None:
        self.recorder = recorder
        self.events = list(events)
        self.replacement = replacement
        self.live = live or {}
        self.kinds = {event.name: event.kind for event in events}
        self.changed = False
        recorder.refusal = None

    def call(self, name: str, /, **arguments: Any) -> Any:
        if self.recorder.refusal:
            raise self.recorder.refusal
        if self.changed:
            return self._call_after_change(name, arguments)
        if not self.events:
            raise self.recorder.refuse(
                f"Missing recorded response for {name}; no live fallback is allowed"
            )
        event = self.events.pop(0)
        clean = self.recorder.redactor.snapshot(arguments)
        if event.name != name or not same_json(event.arguments, clean):
            raise self.recorder.refuse(
                f"Replay mismatch at event {event.seq}: tool name or arguments differ; "
                "inspect the recorded event"
            )
        return self._use(event, arguments)

    def _call_after_change(self, name: str, arguments: dict[str, Any]) -> Any:
        """The same call gets its saved answer. A new call runs only if the caller named it."""
        clean = self.recorder.redactor.snapshot(arguments)
        for event in self.events:
            same = event.name == name and same_json(event.arguments, clean)
            if same and event.status == "ok":
                self.events.remove(event)
                return self._use(event, arguments)
        if name in self.live:
            kind = self.kinds.get(name, "tool")
            return self.recorder._record(kind, name, self.live[name], arguments, origin="live")
        raise self.recorder.refuse(
            f"Blocked: after the change the workflow called {name} with new arguments, and {name} "
            "is not named in live. Name it only if a fork may really run it: as `live` in the "
            f"workflow class, or as execute(..., live={{{name!r}: function}})"
        )

    def _use(self, event: Event, arguments: dict[str, Any]) -> Any:
        if event.status != "ok":
            raise self.recorder.refuse(
                f"Event {event.seq} is {event.status}; only completed responses can be replayed"
            )
        if event.adapter_version != "1":
            raise self.recorder.refuse(f"Unsupported adapter version at event {event.seq}")
        replaced = self.replacement is not None and self.replacement[0] == event.seq
        self.changed = self.changed or replaced
        result = deepcopy(self.replacement[1] if replaced else event.result)
        self.recorder.emit(
            event.kind,
            event.name,
            result,
            arguments=arguments,
            origin="replaced" if replaced else "replayed",
        )
        return result

    def finish(self) -> None:
        # The agent may have caught the error and gone on. Its decision must not count.
        if self.recorder.refusal:
            raise self.recorder.refusal
        # After a new answer, the workflow may no longer need every saved answer.
        if self.events and not self.changed:
            raise BlackboxError(
                "Workflow did not consume all recorded responses; version or branch mismatch"
            )


class InventoryWorkflow:
    name = "inventory-investigation"
    version = "1"

    def initial_state(self) -> dict:
        return {"step": "lookup", "sku": "PUMP-042", "required": 20}

    def resume(self, state: dict, io: Any, recorder: Recorder) -> None:
        if (
            state.get("step") != "lookup"
            or state.get("sku") != "PUMP-042"
            or state.get("required") != 20
        ):
            raise BlackboxError("Invalid inventory checkpoint")
        recorder.emit("checkpoint", "before-inventory", state)
        stock = Stock.model_validate(io.call("inventory.lookup", sku=state["sku"]))
        if stock.sku != state["sku"]:
            raise BlackboxError("Inventory response SKU does not match checkpoint")
        recorder.emit(
            "decision",
            "fulfillment-plan",
            {
                "action": "expedite_purchase"
                if stock.available < state["required"]
                else "allocate_existing_stock",
                "units": max(0, state["required"] - stock.available),
                "evidence_age_hours": stock.age_hours,
                "explanation": f"Reported {stock.available} units for a {state['required']}-unit order.",
            },
        )


class FixtureIO:
    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder

    def call(self, name: str, /, **arguments: Any) -> Any:
        return self.recorder.call(
            name, lambda sku: {"sku": sku, "available": 0, "age_hours": 48}, **arguments
        )


WORKFLOWS: dict[str, Workflow] = {
    "buying-agent": BuyingAgent(),
    "inventory-investigation": InventoryWorkflow(),
}


def load_workflow(place: str) -> None:
    """Register a workflow from the user's own code. `place` is module:Class."""
    module, _, name = place.partition(":")
    sys.path.insert(0, os.getcwd())
    try:
        workflow = getattr(import_module(module), name)()
        WORKFLOWS[workflow.name] = workflow
    except (ImportError, AttributeError, TypeError, ValueError) as error:
        raise BlackboxError(f"Cannot load {place!r}: {error}; use module:Class") from error


def demo(store: Store) -> Run:
    workflow = InventoryWorkflow()
    with Recorder(
        workflow.name, store=store, workflow=workflow.name, workflow_version=workflow.version
    ) as recorder:
        with recorder.span("investigate-shortage"):
            workflow.resume(workflow.initial_state(), FixtureIO(recorder), recorder)
    return store.load(recorder.run.id)


def same_rules(source: Run, redactor: Redactor | None) -> Redactor:
    """The new run must hide what the recorded run hid. Secret texts are not in the file."""
    if redactor is None:
        if source.own_redactor:
            raise BlackboxError(
                "This run was recorded with secret texts or an own redactor class, which are not saved; "
                "call execute(..., redactor=...) with the same redactor"
            )
        return Redactor(keys=tuple(source.redaction_keys))
    missing = set(source.redaction_keys) - redactor.keys
    if missing:
        raise BlackboxError(
            f"The redactor does not hide {sorted(missing)}, but the recorded run did"
        )
    return redactor


def execute(
    store: Store,
    run_id: str,
    replacement: tuple[int, Any] | None = None,
    *,
    redactor: Redactor | None = None,
    live: dict[str, Callable[..., Any]] | None = None,
) -> Run:
    if live and not replacement:
        raise BlackboxError("live functions run only after a replaced answer; none was given")
    source = store.load(run_id)
    redactor = same_rules(source, redactor)
    workflow = WORKFLOWS.get(source.workflow or "")
    if workflow is None or workflow.version != source.workflow_version:
        raise BlackboxError(
            f"No compatible workflow registered for {source.workflow!r}, "
            f"version {source.workflow_version!r}; load yours with --workflow module:Class, "
            "or use inspect to read the run"
        )
    if source.status != "ok":
        raise BlackboxError("Incomplete or failed run; inspect it instead of replaying")
    if live is None:
        # The command line and the web page cannot pass functions, so the workflow names them.
        live = getattr(workflow, "live", None)
    responses = [event for event in source.events if event.kind in ("tool", "model")]
    if any("[REDACTED]" in event.model_dump_json() for event in source.events):
        raise BlackboxError(
            "Redacted traces support playback only; original inputs cannot be recovered"
        )
    state = workflow.initial_state()
    first = next((e for e in source.events if e.kind in ("checkpoint", "tool", "model")), None)
    if first is not None and first.kind == "checkpoint":
        state = deepcopy(first.result)
    checkpoint_seq = None
    if replacement:
        redactor.snapshot(replacement[1])  # an answer that is not plain JSON is refused here
        target = next((event for event in responses if event.seq == replacement[0]), None)
        if target is None:
            raise BlackboxError("Replacement must select a recorded tool/model response")
        checkpoints = [
            event
            for event in source.events
            if event.kind == "checkpoint" and event.seq < target.seq
        ]
        if not checkpoints:
            raise BlackboxError("No checkpoint precedes this response")
        checkpoint = checkpoints[-1]
        checkpoint_seq = checkpoint.seq
        state = deepcopy(checkpoint.result)
        responses = [event for event in responses if event.seq > checkpoint.seq]
    with Recorder(
        source.name,
        store=store,
        redactor=redactor,
        workflow=workflow.name,
        workflow_version=workflow.version,
        parent_run=source.id,
        fork_checkpoint=checkpoint_seq,
        policy="fork" if replacement else "offline",
    ) as recorder:
        io = RecordedIO(recorder, responses, replacement, live)
        workflow.resume(state, io, recorder)
        io.finish()
        # A fork is meant to differ. A plain replay must reach the recorded outcome.
        if not replacement and compare(source, store.load(recorder.run.id))["changes"]:
            recorder.run.status = "diverged"
    return store.load(recorder.run.id)


def side_by_side(left: list[Event], right: list[Event]) -> list[tuple[Event | None, Event | None]]:
    """Pair steps of the same name from the start, then from the end, then what is left between.

    A new answer can make a run shorter or longer. Its last decision must still meet the old one.
    """

    def same(a: Event, b: Event) -> bool:
        return (a.kind, a.name) == (b.kind, b.name)

    shorter = min(len(left), len(right))
    start = 0
    while start < shorter and same(left[start], right[start]):
        start += 1
    end = 0
    while end < shorter - start and same(left[-1 - end], right[-1 - end]):
        end += 1
    left_end, right_end = len(left) - end, len(right) - end
    return [
        *zip(left[:start], right[:start]),
        *zip_longest(left[start:left_end], right[start:right_end]),
        *zip(left[left_end:], right[right_end:]),
    ]


def compare(left: Run, right: Run) -> dict:
    original = [event for event in left.events if event.kind != "span"]
    if right.parent_run == left.id and right.fork_checkpoint is not None:
        original = [event for event in original if event.seq >= right.fork_checkpoint]
    revised = [event for event in right.events if event.kind != "span"]
    changes = []
    for index, (before, after) in enumerate(side_by_side(original, revised)):
        fields = {"kind", "name", "arguments", "result", "status", "error"}
        a = before.model_dump(include=fields) if before else None
        b = after.model_dump(include=fields) if after else None
        if not same_json(a, b):
            changes.append(
                {
                    "position": index + 1,
                    "original_event": before.seq if before else None,
                    "fork_event": after.seq if after else None,
                    "before": a,
                    "after": b,
                }
            )
    return {
        "original": left.id,
        "revised": right.id,
        "first_divergence": changes[0] if changes else None,
        "changes": changes,
    }
