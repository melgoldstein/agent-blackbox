"""The main demo: change one look-up of a small tool-calling agent and get another decision."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_blackbox import Store
from agent_blackbox import demo as agent
from agent_blackbox.schema import BlackboxError, Event
from agent_blackbox.workflow import compare, execute, side_by_side

ROOT = Path(__file__).parents[1]
FRESH = {"sku": "PUMP-042", "available": 24, "age_hours": 0}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


@pytest.fixture
def calls(monkeypatch):
    """Counts every real call of a tool and of the scripted model."""
    names = []

    def counted(name, function):
        return lambda **arguments: names.append(name) or function(**arguments)

    for name, function in agent.TOOLS.items():
        monkeypatch.setitem(agent.TOOLS, name, counted(name, function))
    model = counted("model", agent.scripted_model)
    monkeypatch.setattr(agent, "scripted_model", model)
    monkeypatch.setitem(agent.BuyingAgent.live, "model", model)
    return names


def steps(run):
    return [(event.name, event.origin) for event in run.events if event.kind in ("tool", "model")]


def test_the_agent_makes_several_model_calls_and_uses_two_tools(store, calls):
    run = agent.demo(store)
    assert calls == ["model", "stock.lookup", "model", "order.create", "model"]
    assert [event.kind for event in run.events] == [
        "checkpoint", "model", "tool", "model", "tool", "model", "decision",
    ]  # fmt: skip
    assert run.events[-1].result == {"answer": "I ordered 20 units.", "units_ordered": 20}


def test_replay_calls_nothing(store, calls):
    run = agent.demo(store)
    calls.clear()
    assert execute(store, run.id).status == "ok"
    assert calls == []


def test_another_look_up_gives_another_decision_and_no_order(store, calls):
    run = agent.demo(store)
    calls.clear()
    child = execute(store, run.id, (3, FRESH))
    assert child.status == "ok"
    assert child.events[-1].result == {
        "answer": "24 units are in stock. No order is needed.",
        "units_ordered": 0,
    }
    assert steps(child) == [("model", "replayed"), ("stock.lookup", "replaced"), ("model", "live")]
    assert calls == ["model"]


def test_a_new_order_is_blocked(store, calls):
    run = agent.demo(store)
    calls.clear()
    with pytest.raises(BlackboxError, match="Blocked.*order.create"):
        execute(store, run.id, (3, {**FRESH, "available": 5}))
    assert calls == ["model"]


def test_a_replacement_without_a_number_gives_a_clear_error(store):
    run = agent.demo(store)
    for answer in ({}, "none", {"available": "24"}):
        with pytest.raises(ValueError, match="whole number"):
            execute(store, run.id, (3, answer))


def test_the_agent_stops_if_the_model_never_answers(store, calls, monkeypatch):
    monkeypatch.setattr(
        agent,
        "scripted_model",
        lambda messages: {"tool": "stock.lookup", "arguments": {"sku": "A"}},
    )
    with pytest.raises(BlackboxError, match="no answer after 5"):
        agent.demo(store)
    assert calls == ["stock.lookup"] * 5


def test_comparison_puts_the_two_decisions_side_by_side(store):
    run = agent.demo(store)
    child = execute(store, run.id, (3, FRESH))
    result = compare(run, child)
    assert result["first_divergence"]["original_event"] == 3
    pairs = [
        [side and side["name"] for side in (change["before"], change["after"])]
        for change in result["changes"]
    ]
    assert pairs == [
        ["stock.lookup", "stock.lookup"],
        ["model", "model"],
        ["order.create", None],
        ["model", None],
        ["supply-plan", "supply-plan"],
    ]


@pytest.mark.parametrize(
    "left, right, pairs",
    [
        ("abc", "abc", "aa bb cc"),
        ("abd", "acd", "aa bc dd"),
        ("abcd", "ad", "aa b- c- dd"),
        ("ad", "abcd", "aa -b -c dd"),
        ("aaa", "a", "aa a- a-"),
        ("ab", "", "a- b-"),
    ],
)
def test_steps_are_paired_from_both_ends(left, right, pairs):
    def events(names):
        return [
            Event(seq=seq, kind="tool", name=name, start_ns=0) for seq, name in enumerate(names, 1)
        ]

    found = side_by_side(events(left), events(right))
    assert " ".join((a.name if a else "-") + (b.name if b else "-") for a, b in found) == pairs


def test_the_command_line_shows_the_demo(tmp_path):
    def blackbox(*command):
        command = [sys.executable, "-m", "agent_blackbox.cli", *command]
        return json.loads(subprocess.check_output(command, cwd=tmp_path))

    run = blackbox("demo")
    assert run["workflow"] == "buying-agent"
    answer = ROOT / "examples" / "corrected-stock.json"
    child = blackbox("fork", run["id"], "--replace-event", "3", "--response", str(answer))
    assert child["events"][-1]["result"]["units_ordered"] == 0


def test_the_example_script_prints_both_decisions(tmp_path):
    script = ROOT / "examples" / "capture_demo.py"
    text = subprocess.check_output([sys.executable, script, tmp_path], text=True)
    recorded, fork = text.split("FORK")
    assert "I ordered 20 units." in recorded and "No order is needed." in fork
    assert "order.create" in recorded and "order.create" not in fork
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert recorded.strip() in readme and f"FORK{fork}".strip() in readme
