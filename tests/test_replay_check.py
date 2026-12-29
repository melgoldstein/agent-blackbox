"""A replay that reaches another decision must say so."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox import cli
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import WORKFLOWS, Stock, compare, demo, execute

ROOT = Path(__file__).parents[1]


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


@pytest.fixture
def changed_code(monkeypatch):
    """The decision code changed, but nobody changed the workflow version."""

    def resume(state, io, recorder):
        recorder.emit("checkpoint", "before-inventory", state)
        Stock.model_validate(io.call("inventory.lookup", sku=state["sku"]))
        recorder.emit("decision", "fulfillment-plan", {"action": "do_nothing"})

    return lambda: monkeypatch.setattr(WORKFLOWS["inventory-investigation"], "resume", resume)


def run_cli(monkeypatch, capsys, store, *arguments):
    monkeypatch.setattr(sys, "argv", ["blackbox", "--db", str(store.path), *arguments])
    try:
        cli.main()
        code = 0
    except SystemExit as stop:
        code = stop.code
    return code, *capsys.readouterr()


def test_replay_with_another_decision_is_not_ok(store, changed_code):
    run = demo(store)
    changed_code()
    child = execute(store, run.id)
    assert child.status == store.load(child.id).status == "diverged"
    assert compare(run, child)["first_divergence"]["original_event"] == 4
    with pytest.raises(BlackboxError, match="Incomplete"):
        execute(store, child.id)


def test_same_decision_and_fork_stay_ok(store):
    run = demo(store)
    assert execute(store, run.id).status == "ok"
    fork = execute(store, run.id, (3, {"sku": "PUMP-042", "available": 24, "age_hours": 0}))
    assert fork.status == "ok"
    assert execute(store, fork.id).status == "ok"


def test_check_has_its_own_exit_code(store, changed_code, monkeypatch, capsys):
    run = demo(store)
    code, out, err = run_cli(monkeypatch, capsys, store, "replay", run.id, "--check")
    assert (code, json.loads(out)["status"], err) == (0, "ok", "")
    changed_code()
    code, out, err = run_cli(monkeypatch, capsys, store, "replay", run.id, "--check")
    child = json.loads(out)
    assert (code, child["status"]) == (1, "diverged")
    assert f"compare {run.id} {child['id']}" in err
    code, out, err = run_cli(monkeypatch, capsys, store, "replay", run.id, "--offline")
    assert (code, json.loads(out)["status"]) == (0, "diverged") and "compare" in err
    assert run_cli(monkeypatch, capsys, store, "replay", "missing", "--check")[0] == 2


def record_steps(store, monkeypatch, resume):
    """Record a small workflow made of this one function. The test may change it afterwards."""

    class Small:
        name, version = "small", "1"

        def initial_state(self):
            return {}

    monkeypatch.setitem(WORKFLOWS, "small", Small())
    monkeypatch.setattr(Small, "resume", staticmethod(resume), raising=False)

    class Live:
        def call(self, name, /, **arguments):
            return recorder.call(name, lambda **_: 7, **arguments)

    with Recorder("small", store=store, workflow="small", workflow_version="1") as recorder:
        resume({}, Live(), recorder)
    return store.load(recorder.run.id), Small


@pytest.mark.parametrize("before, after", [(1, True), (0, False), (1, 1.0), ([1], [True])])
def test_a_decision_of_another_type_is_another_decision(store, monkeypatch, before, after):
    def decide(value):
        return lambda state, io, recorder: recorder.emit("decision", "plan", {"approve": value})

    run, workflow = record_steps(store, monkeypatch, decide(before))
    assert execute(store, run.id).status == "ok"
    monkeypatch.setattr(workflow, "resume", staticmethod(decide(after)))
    child = execute(store, run.id)
    assert child.status == "diverged" and len(compare(run, child)["changes"]) == 1


def test_an_argument_of_another_type_is_another_call(store, monkeypatch):
    def ask(flag):
        return lambda state, io, recorder: io.call("approve", flag=flag)

    run, workflow = record_steps(store, monkeypatch, ask(1))
    monkeypatch.setattr(workflow, "resume", staticmethod(ask(True)))
    with pytest.raises(BlackboxError, match="mismatch"):
        execute(store, run.id)


def test_a_replay_with_another_checkpoint_is_not_ok(store, monkeypatch):
    def steps(note):
        def resume(state, io, recorder):
            recorder.emit("checkpoint", "start", {})
            recorder.emit("checkpoint", "middle", {"note": note})
            recorder.emit("decision", "plan", "same")

        return resume

    run, workflow = record_steps(store, monkeypatch, steps("old"))
    monkeypatch.setattr(workflow, "resume", staticmethod(steps("new")))
    assert execute(store, run.id).status == "diverged"


@pytest.mark.parametrize(
    "change", [{"arguments": {"sku": "B"}}, {"status": "error"}, {"error": "timeout"}]
)
def test_compare_reports_another_argument_and_a_failed_call(store, change):
    left = demo(store)
    right = left.model_copy(update={"id": "other", "events": list(left.events)})
    right.events[2] = left.events[2].model_copy(update=change)
    assert [entry["original_event"] for entry in compare(left, right)["changes"]] == [3]


def test_run_with_an_unused_answer_is_refused(store):
    with Recorder(
        "extra", store=store, workflow="inventory-investigation", workflow_version="1"
    ) as recorder:
        state = {"step": "lookup", "sku": "PUMP-042", "required": 20}
        recorder.emit("checkpoint", "before-inventory", state)
        stock = {"sku": "PUMP-042", "available": 0, "age_hours": 48}
        recorder.call("inventory.lookup", lambda sku: stock, sku="PUMP-042")
        recorder.call("inventory.lookup", lambda sku: stock, sku="PUMP-042")
    with pytest.raises(BlackboxError, match="consume"):
        execute(store, recorder.run.id)


def test_saved_recording_is_a_working_ci_check(tmp_path):
    script = ROOT / "examples" / "check_recording.py"
    result = subprocess.run([sys.executable, script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    recording = json.loads((script.parent / "recorded-run.json").read_text(encoding="utf-8"))
    recording["events"][-1]["result"]["units_ordered"] = 19
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(recording), encoding="utf-8")
    result = subprocess.run([sys.executable, script, changed], capture_output=True, text=True)
    assert result.returncode == 1 and "another outcome" in result.stderr
